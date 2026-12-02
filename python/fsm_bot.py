"""Bot por máquina de estados (FSM) + controle PD de distância.

É o controlador "malha interna": decide a cada frame o que o Penitente faz.
As reações a cada ataque vêm de attacks.json, que o trainer.py (malha externa,
com aprendizado) atualiza. Ou seja: treine com o trainer e lute com este.

    python fsm_bot.py                       # luta de verdade
    python fsm_bot.py --treino --lutas 10   # invencível + vida virtual, 10 lutas e para
    python fsm_bot.py --speed 3

Estados
    APROXIMAR  longe demais: anda até a chefe (controle PD)
    NEUTRO     na distância certa, sem ataque perigoso: segura posição (PD)
    GUARDA     a chefe começou um ataque conhecido: não se compromete, espera o tempo da reação
    ESQUIVAR   executando pulo/dash (travado até terminar)
    ATACAR     no alcance e seguro: um golpe por janela (cooldown)
    PUNIR      logo após esquivar sem levar dano: sequência curta de golpes
    CURAR      vida baixa e nenhum perigo por perto
    ARGOLA     fogo no chão: vai até as argolas mágicas e fica pendurado (parkour.py)

Parâmetros ajustáveis ficam em fsm_params.json (criado na primeira execução).
Saídas em python/training/:
    fsm_live.json      estado atual (atualizado a cada segundo)  <- bom para o Claude ler
    fsm_lutas.csv      uma linha por luta (modo --treino)
    fsm_eventos.jsonl  cada troca de estado, com o motivo e o dano levado no estado anterior
    fsm_resumo.txt     resumo: vitórias, dano por estado e por ataque da chefe

F8 no jogo pausa. Ctrl+C encerra (salvando o resumo).
"""
import argparse
import collections
import csv
import json
import os
import sys
import time

from blasbot import BlasBot, main_anim
from families import Tracker, punish_window
from parkour import RingSeeker

ap = argparse.ArgumentParser()
ap.add_argument("--speed", type=float, default=1.0)
ap.add_argument("--god", action="store_true", help="invencível (sem vida virtual)")
ap.add_argument("--treino", action="store_true",
                help="invencível + vida virtual: conta vitórias/derrotas e recomeça a luta sozinho")
ap.add_argument("--lutas", type=int, default=0, help="com --treino: para depois de N vidas (0 = sem fim)")
ap.add_argument("--win-hp", type=int, default=250, help="vitória (modo --treino) com a chefe nesta vida")
ap.add_argument("--max-luta", type=float, default=240.0, help="segundos de jogo até declarar empate")
ap.add_argument("--params", default="fsm_params.json")
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--port", type=int, default=7777)
args = ap.parse_args()

DEFAULTS = {
    "keep_min": 1.5,          # distância mínima da chefe
    "keep_max": 3.5,          # distância máxima
    "target_dist": 2.4,       # alvo do controlador PD
    "kp": 0.9,                # ganho proporcional (erro de distância -> analógico)
    "kd": 0.08,               # ganho derivativo (velocidade relativa)
    "deadband": 0.25,         # zona morta do PD (evita tremer parado)
    "attack_range": 2.6,
    "attack_cooldown": 0.55,
    "punish_hits": 2,         # golpes no PUNIR
    "punish_window": 0.9,     # segundos após a esquiva em que pode punir
    "punish_cooldown": 0.35,
    "dodge_time": 0.35,       # quanto tempo ESQUIVAR trava os comandos
    "dodge_cooldown": 0.30,
    "guard_lead": 0.6,        # GUARDA começa até X s antes da reação agendada
    "hazard_dx": 1.2,         # distância horizontal de um perigo para esquivar
    "hazard_low": 0.8,        # perigo abaixo de y+X -> pula; senão dash
    "heal_below": 0.35,
    "heal_cooldown": 3.0,
}

OUT = "training"
os.makedirs(OUT, exist_ok=True)
LIVE = os.path.join(OUT, "fsm_live.json")
LUTAS = os.path.join(OUT, "fsm_lutas.csv")
EVENTOS = os.path.join(OUT, "fsm_eventos.jsonl")
RESUMO = os.path.join(OUT, "fsm_resumo.txt")


def load_params():
    p = dict(DEFAULTS)
    if os.path.exists(args.params):
        with open(args.params, encoding="utf-8") as f:
            p.update(json.load(f))
    else:
        with open(args.params, "w", encoding="utf-8") as f:
            json.dump(DEFAULTS, f, indent=2)
    return p


def load_attacks():
    """attacks.json v2 (por golpe, gerado pelo trainer): {família: {reaction, delay, punish}}."""
    if not os.path.exists("attacks.json"):
        return {}
    with open("attacks.json", encoding="utf-8") as f:
        d = json.load(f)
    if d.get("version") != 2:
        print("Aviso: attacks.json no formato antigo (por animação); ignorando. Rode o trainer v2.")
        return {}
    return d.get("families", {})


def sign(x):
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


def clamp(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))



class FSM:
    def __init__(self, bot, P, attacks):
        self.bot, self.P, self.A = bot, P, attacks
        self.t = 0.0
        self.state, self.state_t0, self.reason = "NEUTRO", 0.0, "início"
        self.state_dmg = 0
        # ataque atual da chefe
        self.tr = Tracker()                     # golpe atual (família) e fase
        self.pk = RingSeeker(bot, log_path=os.path.join(OUT, "fsm_parkour.jsonl"))
        self.prev_t = None
        self.clip, self.reacted, self.punish_seq = None, False, -1
        # temporizadores
        self.busy_until = self.next_attack = self.next_dodge = self.next_heal = 0.0
        self.dodge_dmg = 0
        self.punish_until, self.punish_left = 0.0, 0
        # dano
        self.last_dmg, self.last_hp = None, None
        # estatísticas
        self.dmg_by_state = collections.Counter()
        self.dmg_by_clip = collections.Counter()
        self.time_by_state = collections.Counter()
        self.transitions = 0
        # lutas (modo --treino)
        self.ep, self.ep_t0, self.ep_dmg, self.vlife, self.boss_hp0 = 0, None, 0, None, None
        self.wait_heal = True
        self.results = []
        self.ev = open(EVENTOS, "a", encoding="utf-8")
        new = not os.path.exists(LUTAS)
        self.lf = open(LUTAS, "a", newline="", encoding="utf-8")
        self.lw = csv.writer(self.lf)
        if new:
            self.lw.writerow(["luta", "resultado", "duracao_s", "dano_levado", "dano_na_chefe", "hora"])
        self.next_live = 0.0

    # ------------------------------------------------------------ transições
    def go(self, state, reason):
        if state == self.state:
            return
        self.ev.write(json.dumps({"t": round(self.t, 2), "de": self.state, "para": state, "motivo": reason,
                                  "dano_no_anterior": self.state_dmg, "clip": self.clip},
                                 ensure_ascii=False, separators=(",", ":")) + "\n")
        self.time_by_state[self.state] += self.t - self.state_t0
        self.state, self.state_t0, self.reason, self.state_dmg = state, self.t, reason, 0
        self.transitions += 1

    # ------------------------------------------------------------ ações
    def dodge(self, kind, toward, reason):
        b, P = self.bot, self.P
        if kind == "jump":
            b.input(); b.tap("Jump", 3)
        elif kind == "dash_away":
            b.input(h=-toward); b.tap("Dash", 2)
        elif kind == "dash_through":
            b.input(h=toward); b.tap("Dash", 2)
        else:
            return False
        self.busy_until = self.t + P["dodge_time"]
        self.next_dodge = self.t + P["dodge_cooldown"]
        self.dodge_dmg = 0
        self.go("ESQUIVAR", f"{kind}: {reason}")
        return True

    def pd(self, dist, rel_v, toward):
        """Controle PD da distância. erro > 0 = longe demais -> anda para a chefe."""
        P = self.P
        err = dist - P["target_dist"]
        if abs(err) < P["deadband"]:
            return 0.0
        # rel_v = velocidade com que a distância diminui; amortece aproximações rápidas
        u = P["kp"] * err - P["kd"] * rel_v
        return clamp(u) * toward

    # ------------------------------------------------------------ passo
    def step(self, s):
        P = self.P
        self.t = s["t"]
        dt = 0.0 if self.prev_t is None else max(0.0, min(0.2, self.t - self.prev_t))
        self.prev_t = self.t
        p, boss = s["player"], s.get("boss")

        # dano neste passo (usa o contador do plugin se existir)
        if "dmg" in p:
            delta = 0 if self.last_dmg is None else max(0, p["dmg"] - self.last_dmg)
            self.last_dmg = p["dmg"]
        else:
            delta = 0 if self.last_hp is None else max(0, self.last_hp - p["hp"])
        self.last_hp = p["hp"]
        if delta:
            self.state_dmg += delta
            self.dodge_dmg += delta
            self.dmg_by_state[self.state] += delta
            self.dmg_by_clip[self.clip or "-"] += delta
            self.pk.note_damage(delta)
            if self.ep_t0 is not None:
                self.ep_dmg += delta
                self.vlife -= delta

        if not boss or boss.get("maxhp", 0) <= 0:
            self.bot.input()
            return

        # episódios (modo treino)
        if args.treino:
            if self.ep_t0 is None:
                if self.wait_heal and boss["hp"] / max(1, boss["maxhp"]) < 0.5:
                    self.bot.input(); return          # nova luta: esperando a cura da chefe aparecer
                self.wait_heal = False
                self.ep += 1
                self.ep_t0, self.ep_dmg, self.vlife, self.boss_hp0 = self.t, 0, p["maxhp"], boss["hp"]
            frac = boss["hp"] / max(1, boss["maxhp"])
            if self.vlife <= 0:
                return self.end_fight(boss, "D")
            if boss["hp"] <= args.win_hp:
                return self.end_fight(boss, "V")
            if self.t - self.ep_t0 > args.max_luta:
                return self.end_fight(boss, "E")

        dx = boss["x"] - p["x"]
        toward = sign(dx) or 1.0
        dist = abs(dx)
        rel_v = p.get("vx", 0.0) * toward      # > 0 = Penitente se aproximando

        # golpe atual da chefe (família); tempos desde o início da ocorrência (anticipation)
        a = main_anim(boss)
        _, started = self.tr.update(a["clip"] if a else None, self.t)
        if started:
            self.reacted = False
        clip = self.clip = self.tr.fam
        rule = self.A.get(clip or "", {})
        reaction = rule.get("reaction", "ignore")
        in_band = rule.get("min_dist", 0) <= dist <= rule.get("max_dist", 99)
        since = self.tr.since(self.t)
        learned_punish = rule.get("punish")
        window = punish_window(self.tr.fam, self.tr.phase)
        # punição aprendida: ao entrar na recovery/idle, bate N vezes (andando até a chefe)
        if window and learned_punish is not None and self.punish_seq != self.tr.seq:
            self.punish_seq = self.tr.seq
            self.punish_left = int(learned_punish)
            self.punish_until = self.t + P["punish_window"]

        # 0) fogo no chão com argolas na tela: parkour tem prioridade
        if self.pk.step(s, self.t, dt):
            self.go("ARGOLA", "pendurado" if p.get("ring") else "indo para a argola")
            return

        # 1) ESQUIVAR trava tudo até acabar
        if self.state == "ESQUIVAR":
            if self.t < self.busy_until:
                return
            if self.dodge_dmg == 0 and not self.A:   # sem aprendizado: pune após esquiva limpa
                self.punish_until = self.t + P["punish_window"]
                self.punish_left = int(P["punish_hits"])
            self.go("NEUTRO", "esquiva terminou")

        # 2) reação aprendida (attacks.json) no tempo certo
        if not self.reacted and reaction not in ("ignore", "punish") and in_band:
            if since >= rule.get("delay", 0.0):
                self.reacted = True
                if self.dodge(reaction, toward, f"attacks.json[{clip}]"):
                    return
            elif rule.get("delay", 0.0) - since <= P["guard_lead"]:
                self.go("GUARDA", f"{clip} vem em {rule.get('delay', 0) - since:.2f}s")
                self.bot.input(h=self.pd(dist, rel_v, toward) * 0.5)
                return
        if reaction == "punish" and not self.reacted:
            self.reacted = True
            self.punish_until = self.t + P["punish_window"]
            self.punish_left = int(P["punish_hits"])

        # 3) perigo geométrico (hitbox ativa perto)
        hazards = s.get("hazards", [])
        if self.t >= self.next_dodge:
            for h in hazards:
                hx = abs(h["x"] - p["x"]) - h["w"] / 2
                bottom, top = h["y"] - h["h"] / 2, h["y"] + h["h"] / 2
                if hx < P["hazard_dx"] and bottom < p["y"] + 2.0 and top > p["y"] - 0.5:
                    kind = "jump" if bottom < p["y"] + P["hazard_low"] else "dash_away"
                    if self.dodge(kind, toward, f"perigo {h['name'][:24]} a {hx:.2f}"):
                        return

        # 4) punir depois de esquiva limpa
        if self.punish_left > 0 and self.t < self.punish_until:
            self.go("PUNIR", f"janela de punição ({self.punish_left} golpes)")
            if self.t >= self.next_attack:
                self.bot.input(h=toward * 0.3); self.bot.tap("Attack", 2)
                self.next_attack = self.t + P["punish_cooldown"]
                self.punish_left -= 1
            else:
                self.bot.input(h=toward if dist > P["attack_range"] else 0.0)
            return
        self.punish_left = 0 if self.t >= self.punish_until else self.punish_left

        # 5) curar quando seguro
        hpfrac = p["hp"] / max(1, p["maxhp"])
        if (not args.treino and hpfrac < P["heal_below"] and self.t >= self.next_heal
                and not hazards and dist > P["keep_min"]):
            self.go("CURAR", f"vida {hpfrac:.0%}")
            self.bot.input(); self.bot.tap("Flask", 2)
            self.next_heal = self.t + P["heal_cooldown"]
            return

        # 6) atacar se no alcance e sem perigo (só para golpes sem punição aprendida)
        if (learned_punish is None and dist <= P["attack_range"] and not hazards
                and self.t >= self.next_attack):
            self.go("ATACAR", f"no alcance ({dist:.2f})")
            self.bot.input(h=toward * 0.3); self.bot.tap("Attack", 2)
            self.next_attack = self.t + P["attack_cooldown"]
            return

        # 7) posição: PD
        h = self.pd(dist, rel_v, toward)
        if dist > P["keep_max"]:
            self.go("APROXIMAR", f"dist {dist:.2f}")
        else:
            self.go("NEUTRO", f"dist {dist:.2f}")
        self.bot.input(h=h)

    # ------------------------------------------------------------ lutas
    def end_fight(self, boss, result):
        dur = self.t - self.ep_t0
        self.lw.writerow([self.ep, result, round(dur, 1), self.ep_dmg, (self.boss_hp0 or 0) - boss.get("hp", 0),
                          time.strftime("%Y-%m-%d %H:%M:%S")])
        self.lf.flush()
        self.results.append(result)
        if result == "V":
            # chefe chegou a --win-hp: só agora cura tudo e começa outra luta
            print(f"\n  vida {self.ep}: chefe levada a {boss.get('hp')}  ({dur:.0f}s, dano levado {self.ep_dmg})")
            self.bot.input()
            self.bot.heal(player=True, boss=True)
            self.wait_heal = True
        else:
            # vida virtual acabou: só o Penitente "renasce"; a chefe continua com a vida que tem
            word = "vida perdida" if result == "D" else "vida longa demais"
            print(f"\n  vida {self.ep}: {word} ({dur:.0f}s, dano levado {self.ep_dmg}, chefe em {boss.get('hp')})")
            self.bot.heal(player=True, boss=False)
        self.ep_t0 = None
        self.A = load_attacks()          # pega o que o trainer aprendeu nesse meio tempo
        self.write_summary()

    def done(self):
        return args.lutas and len(self.results) >= args.lutas

    # ------------------------------------------------------------ saídas
    def live(self, s):
        if s["ut"] < self.next_live:
            return
        self.next_live = s["ut"] + 1.0
        boss = s.get("boss") or {}
        d = {"hora": time.strftime("%H:%M:%S"), "estado": self.state, "motivo": self.reason,
             "clip_chefe": self.clip, "chefe_hp": [boss.get("hp"), boss.get("maxhp")],
             "penitente_hp": [s["player"]["hp"], s["player"]["maxhp"]],
             "vida_virtual": self.vlife, "luta": self.ep, "resultados": "".join(self.results[-30:]),
             "dano_por_estado": dict(self.dmg_by_state)}
        tmp = LIVE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, LIVE)
        print(f"\r[{self.state:9s}] {self.reason[:40]:40s} | chefe {boss.get('hp')}/{boss.get('maxhp')} "
              f"| {(self.clip or '-')[:26]:26s} | {''.join(self.results[-15:]):15s}", end="", flush=True)

    def write_summary(self):
        r = self.results
        tot = sum(self.dmg_by_state.values())
        lines = [f"Resumo FSM ({time.strftime('%Y-%m-%d %H:%M:%S')})",
                 f"Lutas: {len(r)}  V={r.count('V')} D={r.count('D')} E={r.count('E')}  "
                 f"vitória={100 * r.count('V') / len(r):.0f}%" if r else "Lutas: 0",
                 f"Resultados: {''.join(r)}",
                 f"Trocas de estado: {self.transitions}", "",
                 "Dano levado por estado (onde o bot está errando):"]
        for k, v in self.dmg_by_state.most_common():
            lines.append(f"  {k:10s} {v:6d}  ({100 * v / max(1, tot):.0f}%)   tempo {self.time_by_state[k]:.0f}s")
        lines += ["", "Dano levado por ataque da chefe (reação atual no attacks.json):"]
        for k, v in self.dmg_by_clip.most_common(15):
            rule = self.A.get(k, {})
            lines.append(f"  {k[:38]:38s} {v:6d}   {rule.get('reaction', '-')}@{rule.get('delay', '-')}")
        with open(RESUMO, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def close(self):
        self.time_by_state[self.state] += self.t - self.state_t0
        self.write_summary()
        self.ev.close()
        self.lf.close()


def main():
    P, A = load_params(), load_attacks()
    if not A:
        print("Aviso: sem attacks.json; só a esquiva geométrica vai funcionar. Rode o trainer antes.")
    with BlasBot(host=args.host, port=args.port) as bot:
        bot.god(args.god or args.treino)
        bot.timescale(args.speed)
        bot.enable(True)
        fsm = FSM(bot, P, A)
        print(f"FSM ligada a {args.speed}x. F8 pausa, Ctrl+C encerra. Resumo: python/{RESUMO}")
        try:
            for s in bot.states():
                if s.get("type") != "state" or not s.get("bot"):
                    continue
                fsm.step(s)
                fsm.live(s)
                if fsm.done():
                    break
        except KeyboardInterrupt:
            pass
        except ConnectionError as e:
            print(f"\n{e}")
        finally:
            fsm.close()
            # Mantém invencível ao sair: o bot solta o controle e a chefe continuaria batendo.
            # F10 no jogo desliga a invencibilidade quando você reassumir.
            print("\nO Penitente continua INVENCÍVEL (F10 no jogo desliga).")
    print(f"\nFim. Resumo em python/{RESUMO}")


if __name__ == "__main__":
    main()

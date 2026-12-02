"""Treino autônomo contra a Crescencia.

Deixe o Penitente na arena da chefe (luta começada) e rode:

    python trainer.py                 # velocidade 3x
    python trainer.py --speed 5
    python trainer.py --reset         # apaga o que já aprendeu e começa do zero

Como funciona
- O Penitente fica invencível, mas o treinador conta o dano numa "vida virtual".
  Vida virtual zerou = derrota. Chefe abaixo de 15% = vitória. Nos dois casos ele
  cura a chefe e começa outra luta na mesma hora, sem sair da arena.
- Para cada animação (ataque) da chefe ele primeiro OBSERVA algumas vezes, anotando
  em que momento o golpe acerta. Depois TESTA reações (pular, dash para longe,
  dash através) em alguns tempos antes do acerto e fica com a que leva menos dano
  (algoritmo UCB, o mesmo de "multi-armed bandit").
- Tudo fica salvo em python/training/ e continua de onde parou se você reiniciar.
  O melhor resultado vai para attacks.json (usado também pelo rules_bot.py).

Arquivos gerados (python/training/):
  relatorio.txt    resumo legível, atualizado a cada minuto
  episodes.csv     uma linha por luta
  events.jsonl     uma linha por ataque da chefe (reação usada, dano, tempos)
  learn.json       o que foi aprendido (para continuar depois)

F8 no jogo pausa/retoma o bot. Ctrl+C aqui encerra (salvando tudo).
"""
import argparse
import csv
import json
import math
import os
import statistics as st
import sys
import time

from blasbot import BlasBot

ap = argparse.ArgumentParser()
ap.add_argument("--speed", type=float, default=3.0, help="velocidade do jogo (padrão 3x)")
ap.add_argument("--reset", action="store_true", help="esquece o aprendizado anterior")
ap.add_argument("--win-frac", type=float, default=0.15, help="vitória quando a chefe cai abaixo desta fração")
ap.add_argument("--max-episode", type=float, default=240.0, help="segundos de jogo até encerrar uma luta empatada")
ap.add_argument("--host", default="127.0.0.1")
args = ap.parse_args()

OUT = "training"
os.makedirs(OUT, exist_ok=True)
LEARN_PATH = os.path.join(OUT, "learn.json")
EP_PATH = os.path.join(OUT, "episodes.csv")
EV_PATH = os.path.join(OUT, "events.jsonl")
REPORT_PATH = os.path.join(OUT, "relatorio.txt")

# ------------------------------------------------------------------ parâmetros do aprendizado
OBSERVE = 4              # ocorrências só observando antes de testar reações
SAFE_AFTER = 8           # se nunca acertou depois de N ocorrências, ataque é "seguro"
REACTIONS = ["jump", "dash_away", "dash_through"]
LEADS = [0.45, 0.30, 0.15]   # quanto tempo ANTES do acerto típico reagir
UCB_C = 25.0             # exploração (em unidades de dano)
MIN_TRIES_BEST = 3       # tentativas mínimas para um candidato virar "o melhor"

# ------------------------------------------------------------------ comportamento neutro
KEEP_MIN, KEEP_MAX = 1.5, 3.5
ATTACK_RANGE = 2.6
ATTACK_COOLDOWN = 0.55


def sign(x):
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


def main_anim(boss):
    for a in (boss or {}).get("anims") or []:
        if a and a.get("clip"):
            return a
    return None


# ================================================================== aprendizado
class Learner:
    def __init__(self, path, reset=False):
        self.path = path
        self.data = {}
        if not reset and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f).get("clips", {})

    def clip(self, name):
        return self.data.setdefault(name, {"seen": 0, "hit_offsets": [], "delays": None, "cands": {}})

    def candidates(self, d):
        if d["delays"] is None:
            return ["auto"]
        out = ["auto"]
        for r in REACTIONS:
            for dl in d["delays"]:
                out.append(f"{r}@{dl:.2f}")
        return out

    def choose(self, name):
        d = self.clip(name)
        if d["seen"] < OBSERVE:
            return "auto"
        if not d["hit_offsets"]:
            return "auto"                      # nunca acertou: nada a aprender por enquanto
        if d["delays"] is None:
            m = st.median(d["hit_offsets"])
            d["delays"] = sorted({round(max(0.0, m - lead) / 0.05) * 0.05 for lead in LEADS})
        cands = self.candidates(d)
        stats = d["cands"]
        for c in cands:                        # primeiro, testa cada um ao menos uma vez
            if stats.get(c, {}).get("n", 0) == 0:
                return c
        total = sum(stats[c]["n"] for c in cands)
        best, best_score = "auto", float("inf")
        for c in cands:
            s = stats[c]
            mean = s["dmg"] / s["n"]
            score = mean - UCB_C * math.sqrt(math.log(total) / s["n"])   # menor = melhor
            if score < best_score:
                best, best_score = c, score
        return best

    def update(self, name, cand, dmg, first_hit_offset):
        d = self.clip(name)
        d["seen"] += 1
        if first_hit_offset is not None and cand == "auto":
            d["hit_offsets"].append(round(first_hit_offset, 3))
            d["hit_offsets"] = d["hit_offsets"][-40:]
        s = d["cands"].setdefault(cand, {"n": 0, "dmg": 0, "hits": 0})
        s["n"] += 1
        s["dmg"] += dmg
        s["hits"] += 1 if dmg > 0 else 0

    def best(self, name):
        d = self.clip(name)
        best, best_mean = "auto", None
        for c, s in d["cands"].items():
            if s["n"] < MIN_TRIES_BEST:
                continue
            mean = s["dmg"] / s["n"]
            if best_mean is None or mean < best_mean:
                best, best_mean = c, mean
        return best, best_mean

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"clips": self.data}, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    def export_attacks(self, path="attacks.json"):
        cfg = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
        attacks = cfg.setdefault("attacks", {})
        for name in self.data:
            best, _ = self.best(name)
            if best == "auto":
                reaction, delay = "ignore", 0.0
            else:
                reaction, delay = best.split("@")[0], float(best.split("@")[1])
            a = attacks.setdefault(name, {"min_dist": 0.0, "max_dist": 99.0})
            a["reaction"], a["delay"] = reaction, delay
            a["_visto"] = self.data[name]["seen"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)


def parse_cand(c):
    if c == "auto":
        return "auto", 0.0
    r, d = c.split("@")
    return r, float(d)


# ================================================================== controle
class Trainer:
    def __init__(self, bot, learner):
        self.bot, self.L = bot, learner
        self.t = 0.0
        # ocorrência atual de ataque da chefe
        self.occ = None
        self.prev_nt = 0.0
        # ações
        self.busy_until = 0.0
        self.next_attack = 0.0
        self.next_dodge = 0.0
        # luta (episódio)
        self.last_dmg = None
        self.vlife = None
        self.ep = self._count_episodes()
        self.ep_t0 = None
        self.ep_dmg = 0
        self.ep_boss_hp0 = None
        self.results = []            # últimos resultados ("V"/"D"/"E")
        self.wall0 = time.time()
        self.next_save = time.time() + 30
        self.next_report = time.time() + 10
        self.no_boss_since = None
        self.ev = open(EV_PATH, "a", encoding="utf-8")
        new = not os.path.exists(EP_PATH)
        self.epf = open(EP_PATH, "a", newline="", encoding="utf-8")
        self.epw = csv.writer(self.epf)
        if new:
            self.epw.writerow(["luta", "resultado", "duracao_s", "dano_levado", "dano_na_chefe", "hora"])

    def _count_episodes(self):
        if not os.path.exists(EP_PATH):
            return 0
        with open(EP_PATH, encoding="utf-8") as f:
            return max(0, sum(1 for _ in f) - 1)

    # ---------------------------------------------------------------- ações
    def act(self, kind, toward):
        b = self.bot
        if kind == "jump":
            b.tap("Jump", 3)
            self.busy_until = self.t + 0.35
        elif kind == "dash_away":
            b.input(h=-toward); b.tap("Dash", 2)
            self.busy_until = self.t + 0.35
        elif kind == "dash_through":
            b.input(h=toward); b.tap("Dash", 2)
            self.busy_until = self.t + 0.35
        self.next_dodge = self.t + 0.3

    # ---------------------------------------------------------------- ocorrências
    def close_occ(self):
        o = self.occ
        if o is None:
            return
        self.occ = None
        self.L.update(o["clip"], o["cand"], o["dmg"], o["first_hit"])
        self.ev.write(json.dumps({"ep": self.ep, "t": round(o["t0"], 2), "clip": o["clip"], "cand": o["cand"],
                                  "dmg": o["dmg"], "first_hit": o["first_hit"], "dist": o["dist"]},
                                 separators=(",", ":")) + "\n")

    def open_occ(self, clip, dist):
        self.occ = {"clip": clip, "t0": self.t, "cand": self.L.choose(clip), "reacted": False,
                    "dmg": 0, "first_hit": None, "dist": round(dist, 2)}

    # ---------------------------------------------------------------- episódios
    def start_episode(self, s):
        self.ep += 1
        self.ep_t0 = self.t
        self.ep_dmg = 0
        self.vlife = s["player"]["maxhp"]
        self.ep_boss_hp0 = s["boss"]["hp"] if s.get("boss") else None

    def end_episode(self, s, result):
        boss = s.get("boss") or {}
        boss_dmg = (self.ep_boss_hp0 or 0) - boss.get("hp", 0)
        self.epw.writerow([self.ep, result, round(self.t - self.ep_t0, 1), self.ep_dmg, boss_dmg,
                           time.strftime("%Y-%m-%d %H:%M:%S")])
        self.epf.flush()
        self.results.append(result)
        self.results = self.results[-200:]
        word = {"V": "VITÓRIA", "D": "derrota", "E": "empate (tempo)"}[result]
        print(f"\n  luta {self.ep}: {word}  ({self.t - self.ep_t0:.0f}s, levou {self.ep_dmg} de dano)")
        self.close_occ()
        self.bot.heal(player=True, boss=True)        # recomeça a luta
        self.ep_t0 = None

    # ---------------------------------------------------------------- passo
    def step(self, s):
        self.t = s["t"]
        p, boss = s["player"], s.get("boss")

        if "dmg" not in p:
            sys.exit("\nO plugin está desatualizado (não envia o dano). Feche o jogo, rode  bash build.sh  e abra de novo.")

        # dano levado neste passo
        dmg_total = p["dmg"]
        delta = 0 if self.last_dmg is None else max(0, dmg_total - self.last_dmg)
        self.last_dmg = dmg_total

        if not boss or boss.get("maxhp", 0) <= 0:
            self.bot.input()
            if self.no_boss_since is None:
                self.no_boss_since = time.time()
            elif time.time() - self.no_boss_since > 15:
                print("\r  Sem chefe na tela. O Penitente está na arena da Crescencia, com a luta começada?      ",
                      end="", flush=True)
            return
        self.no_boss_since = None

        if self.ep_t0 is None:
            # depois de curar a chefe, espera a cura aparecer antes de começar a próxima luta
            if boss["hp"] / max(1, boss["maxhp"]) < 0.5:
                self.bot.input()
                return
            self.start_episode(s)

        dx = boss["x"] - p["x"]
        toward = sign(dx) or 1.0
        dist = abs(dx)

        # --- ocorrência de ataque (nova animação, ou a mesma recomeçando)
        a = main_anim(boss)
        clip = a["clip"] if a else None
        nt = a.get("nt", 0.0) if a else 0.0
        restarted = self.occ is not None and clip == self.occ["clip"] and nt < self.prev_nt - 0.5
        if clip != (self.occ or {}).get("clip") or restarted:
            self.close_occ()
            if clip:
                self.open_occ(clip, dist)
        self.prev_nt = nt

        # --- contabiliza dano
        if delta > 0:
            self.ep_dmg += delta
            self.vlife -= delta
            if self.occ:
                self.occ["dmg"] += delta
                if self.occ["first_hit"] is None:
                    self.occ["first_hit"] = round(self.t - self.occ["t0"], 3)

        # --- fim de luta?
        frac = boss["hp"] / max(1, boss["maxhp"])
        if self.vlife <= 0:
            self.end_episode(s, "D"); return
        if frac <= args.win_frac:
            self.end_episode(s, "V"); return
        if self.t - self.ep_t0 > args.max_episode:
            self.end_episode(s, "E"); return

        # --- reação aprendida para este ataque
        cand = self.occ["cand"] if self.occ else "auto"
        if cand != "auto" and not self.occ["reacted"]:
            kind, delay = parse_cand(cand)
            if self.t - self.occ["t0"] >= delay:
                self.act(kind, toward)
                self.occ["reacted"] = True
                return

        if self.t < self.busy_until:
            return

        # --- esquiva genérica (só quando o ataque atual não está em teste)
        if cand == "auto" and self.t >= self.next_dodge:
            for h in s.get("hazards", []):
                hx = abs(h["x"] - p["x"]) - h["w"] / 2
                bottom, top = h["y"] - h["h"] / 2, h["y"] + h["h"] / 2
                if hx < 1.2 and bottom < p["y"] + 2.0 and top > p["y"] - 0.5:
                    self.act("jump" if bottom < p["y"] + 0.8 else "dash_away", toward)
                    return

        # --- neutro: distância e um ataque por janela
        h = 0.0
        if dist > KEEP_MAX:
            h = toward
        elif dist < KEEP_MIN:
            h = -toward
        if dist <= ATTACK_RANGE and self.t >= self.next_attack and not s.get("hazards"):
            self.bot.input(h=toward * 0.3)
            self.bot.tap("Attack", 2)
            self.next_attack = self.t + ATTACK_COOLDOWN
            return
        self.bot.input(h=h)

    # ---------------------------------------------------------------- relatórios
    def periodic(self, s):
        now = time.time()
        if now >= self.next_save:
            self.next_save = now + 30
            self.L.save()
            self.L.export_attacks()
            self.ev.flush()
        if now >= self.next_report:
            self.next_report = now + 60
            self.write_report()
        boss = s.get("boss")
        bt = f"chefe {boss['hp']}/{boss['maxhp']}" if boss else "sem chefe"
        vl = f"{max(0, self.vlife)}" if self.vlife is not None else "-"
        last = "".join(self.results[-20:])
        print(f"\r[luta {self.ep}] vida virtual {vl:>4} | {bt} | {(self.occ or {}).get('clip', '-')[:28]:28s} "
              f"{(self.occ or {}).get('cand', ''):16s} | últimas: {last:20s}", end="", flush=True)

    def write_report(self):
        r = self.results
        def rate(xs):
            return f"{100 * xs.count('V') / len(xs):.0f}%" if xs else "-"
        hours = (time.time() - self.wall0) / 3600
        lines = [
            f"Relatório do treino  ({time.strftime('%Y-%m-%d %H:%M:%S')})",
            f"Lutas no total: {self.ep}   nesta sessão: {len(r)}   tempo desta sessão: {hours:.2f} h",
            f"Taxa de vitória  últimas 20: {rate(r[-20:])}   últimas 100: {rate(r[-100:])}",
            f"Últimos resultados (V=vitória D=derrota E=empate): {''.join(r[-40:])}",
            "",
            f"{'ataque':38s} {'visto':>6s} {'acerta em':>9s} {'melhor reação':>18s} {'dano/vez':>8s} {'auto':>6s}",
        ]
        for name, d in sorted(self.L.data.items(), key=lambda kv: -kv[1]["seen"]):
            hit = f"{st.median(d['hit_offsets']):.2f}s" if d["hit_offsets"] else "nunca"
            best, mean = self.L.best(name)
            a = d["cands"].get("auto")
            auto = f"{a['dmg'] / a['n']:.0f}" if a and a["n"] else "-"
            lines.append(f"{name[:38]:38s} {d['seen']:6d} {hit:>9s} {best:>18s} "
                         f"{(f'{mean:.0f}' if mean is not None else '-'):>8s} {auto:>6s}")
        with open(REPORT_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def close(self):
        self.close_occ()
        self.L.save()
        self.L.export_attacks()
        self.write_report()
        self.ev.close()
        self.epf.close()


# ================================================================== principal
def run_once(learner):
    with BlasBot(host=args.host, timeout=120) as bot:
        bot.god(True)
        bot.timescale(args.speed)
        bot.enable(True)
        tr = Trainer(bot, learner)
        print(f"Treinando a {args.speed}x. F8 no jogo pausa. Ctrl+C encerra. Relatório: python/{REPORT_PATH}")
        try:
            for s in bot.states():
                if s.get("type") != "state":
                    continue
                if not s.get("bot"):
                    continue           # pausado com F8
                tr.step(s)
                tr.periodic(s)
        finally:
            tr.close()
            try:
                bot.god(False)
            except OSError:
                pass


if __name__ == "__main__":
    learner = Learner(LEARN_PATH, reset=args.reset)
    if args.reset:
        for pth in (EP_PATH, EV_PATH, REPORT_PATH):
            if os.path.exists(pth):
                os.remove(pth)
    while True:
        try:
            run_once(learner)
            break
        except KeyboardInterrupt:
            print("\nEncerrado. Aprendizado salvo.")
            break
        except ConnectionError as e:
            print(f"\n{e}  Tentando reconectar em 10 s (o jogo fechou?)...")
            time.sleep(10)

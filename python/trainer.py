"""Treino autônomo contra a Crescencia (v2: aprende por GOLPE, defesa e ataque).

Deixe o Penitente na arena da chefe (luta começada) e rode:

    python trainer.py                 # velocidade 3x
    python trainer.py --speed 2
    python trainer.py --k 0.5         # peso do dano causado no custo da punição
    python trainer.py --reset         # apaga o que já aprendeu (training/) e começa do zero

Como funciona
- O Penitente fica invencível, mas o treinador conta o dano numa "vida virtual".
  Vida virtual zerou = vida perdida: só o Penitente "renasce", a CHEFE CONTINUA com a vida que tem.
  Uma LUTA vai da chefe cheia até ela chegar a --win-hp (500 de 3750, ~13%), para o bot ver
  todas as fases; só aí cura tudo e começa outra. Menos vidas gastas por luta = melhor.
  A chefe nunca chega a 0 (morreria de verdade no save); o plugin ainda garante um piso (--boss-floor).
- As animações da chefe são agrupadas por golpe (família, veja families.py):
  BS201_ATK01_boss_anticipation -> attack -> recovery são UMA ocorrência do golpe BS201_ATK01.
  Os tempos contam desde o início da ocorrência (a anticipation, que é o aviso).
- DEFESA por família (UCB): primeiro observa onde o golpe acerta (mediana do 1º acerto),
  depois testa jump / dash_away / dash_through de 0,1 a 0,6 s antes desse acerto.
  Custo = dano levado antes da recovery.
- PUNIÇÃO por família (UCB): na recovery de cada golpe (e no idle) ataca 0, 1, 2 ou 3 vezes,
  andando até a chefe se estiver longe. Custo = dano levado na janela - k * dano causado.
- Tudo é salvo em python/training/ e continua de onde parou. O melhor vai para attacks.json.

Arquivos (python/training/):
  relatorio.txt  resumo legível (atualizado a cada minuto)
  vidas.csv      uma linha por vida virtual (com o número da luta e a vida da chefe no fim)
  events.jsonl   uma linha por ocorrência de golpe
  learn.json     o aprendizado (para continuar depois)
  heartbeat      hora do último estado recebido (usado pelo treino_noturno.sh)
  speed.txt      se existir, sobrepõe --speed a cada reconexão (o watchdog usa para cair a 2x)

F8 no jogo pausa/retoma o bot. Ctrl+C aqui encerra (salvando tudo).
"""
import argparse
import csv
import json
import math
import os
import shutil
import socket
import statistics as st
import sys
import time

from blasbot import BlasBot, main_anim
from families import Tracker, is_attack, is_idle, is_intro, punish_window
from parkour import RingSeeker

ap = argparse.ArgumentParser()
ap.add_argument("--speed", type=float, default=3.0, help="velocidade do jogo (padrão 3x)")
ap.add_argument("--reset", action="store_true", help="esquece o aprendizado anterior")
ap.add_argument("--k", type=float, default=0.5, help="peso do dano causado na chefe no custo da punição")
ap.add_argument("--win-hp", type=int, default=500,
                help="vitória quando a vida da chefe cai a este valor (perto do fim, para ver todas as fases;\n                     nunca deixe chegar a 0: ela morreria de verdade no save)")
ap.add_argument("--boss-floor", type=int, default=400, help="piso de vida da chefe garantido pelo plugin (fica até F11)")
ap.add_argument("--max-episode", type=float, default=240.0, help="segundos de jogo até encerrar uma luta empatada")
ap.add_argument("--out", default="training", help="pasta de saída")
ap.add_argument("--attacks", default="attacks.json")
ap.add_argument("--sem-argolas", action="store_true", help="desliga o parkour nas argolas (fogo no chão)")
ap.add_argument("--eixo-r2", type=int, default=None,
                help="índice do eixo do R2/Engagement (gancho); o plugin salva e lembra nas próximas vezes")
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--port", type=int, default=7777)
args = ap.parse_args()

OUT = args.out
os.makedirs(OUT, exist_ok=True)
LEARN_PATH = os.path.join(OUT, "learn.json")
EP_PATH = os.path.join(OUT, "vidas.csv")       # uma linha por vida (virtual) do Penitente
EV_PATH = os.path.join(OUT, "events.jsonl")
REPORT_PATH = os.path.join(OUT, "relatorio.txt")
HEART_PATH = os.path.join(OUT, "heartbeat")
PARKOUR_PATH = os.path.join(OUT, "parkour.jsonl")   # cada vez que as argolas aparecem
HAZ_PATH = os.path.join(OUT, "dano_perigos.jsonl")   # cada dano + perigos ativos (para o fogo)
SPEED_PATH = os.path.join(OUT, "speed.txt")
TTY = sys.stdout.isatty()

# ------------------------------------------------------------------ parâmetros do aprendizado
OBSERVE = 4              # ocorrências só observando (defesa "auto") antes de testar reações
MIN_HITS = 5             # acertos observados antes de calcular os tempos de reação
MIN_HIT_OFFSET = 0.1     # acertos antes disso não são do golpe (contato/contra-ataque)
REACTIONS = ["jump", "dash_away", "dash_through"]
LEADS = [0.6, 0.45, 0.3, 0.2, 0.1]   # quanto tempo ANTES do acerto típico reagir
UCB_C = 25.0             # exploração (em unidades de custo)
MIN_TRIES_BEST = 3       # tentativas mínimas para um candidato virar "o melhor"
PUNISH = [0, 1, 2, 3]    # golpes seguidos na janela de punição

# ------------------------------------------------------------------ comportamento
KEEP_MIN, KEEP_MAX = 1.5, 3.5     # distância neutra (fora das janelas de punição)
ATTACK_RANGE = 2.6
PUNISH_COOLDOWN = 0.4             # intervalo entre golpes na punição
DODGE_TIME = 0.35


def sign(x):
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


def ucb_pick(stats, cands):
    """Escolhe o candidato de menor custo otimista (UCB). stats[c] = {n, cost}."""
    for c in cands:
        if stats.get(c, {}).get("n", 0) == 0:
            return c
    total = sum(stats[c]["n"] for c in cands)
    best, best_score = cands[0], float("inf")
    for c in cands:
        s = stats[c]
        score = s["cost"] / s["n"] - UCB_C * math.sqrt(math.log(total) / s["n"])
        if score < best_score:
            best, best_score = c, score
    return best


def best_of(stats, min_n=MIN_TRIES_BEST):
    best, mean = None, None
    for c, s in stats.items():
        if s["n"] < min_n:
            continue
        m = s["cost"] / s["n"]
        if mean is None or m < mean:
            best, mean = c, m
    return best, mean


# ================================================================== aprendizado
class Learner:
    VERSION = 2

    def __init__(self, path, reset=False):
        self.path = path
        self.data = {}
        if not reset and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("version") == self.VERSION:
                self.data = d.get("families", {})
            else:
                print("learn.json é do formato antigo (por animação): começando do zero.")

    def fam(self, name):
        return self.data.setdefault(name, {"seen": 0, "hit_offsets": [], "delays": None,
                                           "defense": {}, "punish": {}, "mirror": 0})

    # ------------------------------------------------ defesa
    def defense_cands(self, d):
        out = ["auto"]
        for r in REACTIONS:
            for dl in d["delays"] or []:
                out.append(f"{r}@{dl:.2f}")
        return out

    def choose_defense(self, name):
        d = self.fam(name)
        if d["seen"] < OBSERVE or len(d["hit_offsets"]) < MIN_HITS:
            return "auto"
        # Os candidatos saem da mediana do 1º acerto; se a mediana andar (mais observações
        # do "auto"), recalcula. As estatísticas ficam guardadas por "reação@atraso".
        m = st.median(d["hit_offsets"])
        if d["delays"] is None or abs(m - d.get("delays_base", -9)) > 0.08:
            d["delays"] = sorted({round(max(0.0, m - lead) / 0.05) * 0.05 for lead in LEADS})
            d["delays_base"] = round(m, 3)
        return ucb_pick(d["defense"], self.defense_cands(d))

    # ------------------------------------------------ punição
    def choose_punish(self, name):
        d = self.fam(name)
        return int(ucb_pick(d["punish"], [str(n) for n in PUNISH]))

    # ------------------------------------------------ atualização
    def update(self, o):
        d = self.fam(o["fam"])
        d["seen"] += 1
        d["mirror"] += 1 if o["mirror"] else 0
        if o["first_hit"] is not None and o["first_hit"] >= MIN_HIT_OFFSET and o["def"] == "auto":
            d["hit_offsets"].append(round(o["first_hit"], 3))
            d["hit_offsets"] = d["hit_offsets"][-40:]
        s = d["defense"].setdefault(o["def"], {"n": 0, "cost": 0.0, "hits": 0})
        s["n"] += 1
        s["cost"] += o["dmg_pre"]
        s["hits"] += 1 if o["dmg_pre"] > 0 else 0
        if o["window"]:
            p = d["punish"].setdefault(str(o["punish"]), {"n": 0, "cost": 0.0, "dealt": 0, "taken": 0})
            p["n"] += 1
            p["cost"] += o["dmg_win"] - args.k * o["dealt_win"]
            p["dealt"] += o["dealt_win"]
            p["taken"] += o["dmg_win"]

    def best_defense(self, name):
        return best_of(self.fam(name)["defense"])

    def best_punish(self, name):
        return best_of(self.fam(name)["punish"])

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": self.VERSION, "families": self.data}, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    def export_attacks(self, path):
        """attacks.json v2: por família -> reação, atraso (desde o início da ocorrência) e punição."""
        fams = {}
        for name, d in self.data.items():
            best, mean = self.best_defense(name)
            reaction, delay = ("ignore", 0.0) if best in (None, "auto") else (best.split("@")[0], float(best.split("@")[1]))
            pb, pmean = self.best_punish(name)
            fams[name] = {"reaction": reaction, "delay": delay, "punish": int(pb) if pb is not None else None,
                          "min_dist": 0.0, "max_dist": 99.0, "_visto": d["seen"],
                          "_acerta_em": round(st.median(d["hit_offsets"]), 2) if d["hit_offsets"] else None}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "families": fams}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)


# ================================================================== controle
class Trainer:
    def __init__(self, bot, learner):
        self.bot, self.L = bot, learner
        self.t = 0.0
        self.tr = Tracker()
        self.occ = None
        # ações
        self.busy_until = 0.0
        self.next_attack = 0.0
        self.next_dodge = 0.0
        # luta (episódio)
        self.last_dmg = None
        self.last_boss_hp = None
        self.vlife = None
        self.ep = 0                  # vida virtual atual (contador global)
        self.luta = 1                # luta atual (chefe cheia -> --win-hp)
        self.lives_in_fight = 0
        self.lives_per_fight = []    # vidas gastas em cada luta completa
        self.wait_heal = True        # espera a chefe estar cheia antes de contar
        self.ep_t0 = None
        self.ep_dmg = 0
        self.ep_dealt = 0
        self.results = []            # últimos resultados ("V"/"D"/"E")
        self.dealt_hist = self._load_dealt_hist()
        self.wall0 = time.time()
        self.next_save = time.time() + 30
        self.next_report = time.time() + 10
        self.next_status = 0.0
        self.no_boss_since = None
        self.pk = RingSeeker(bot, log_path=PARKOUR_PATH, enabled=not args.sem_argolas,
                             axis_file=os.path.join(OUT, "eixo_r2.txt"))
        self.prev_t = None
        self.ev = open(EV_PATH, "a", encoding="utf-8")
        self.hz = open(HAZ_PATH, "a", encoding="utf-8")
        new = not os.path.exists(EP_PATH)
        self.epf = open(EP_PATH, "a", newline="", encoding="utf-8")
        self.epw = csv.writer(self.epf)
        if new:
            self.epw.writerow(["vida", "luta", "resultado", "duracao_s", "dano_levado", "dano_na_chefe",
                               "chefe_hp_fim", "hora"])

    def _load_dealt_hist(self):
        """Continua a numeração e as estatísticas de vidas.csv."""
        if not os.path.exists(EP_PATH):
            return []
        with open(EP_PATH, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            return []
        self.ep = int(rows[-1]["vida"])
        per = {}
        for r in rows:
            per.setdefault(int(r["luta"]), []).append(r["resultado"])
        done = [k for k, v in per.items() if "V" in v]
        self.lives_per_fight = [len(per[k]) for k in sorted(done)][-50:]
        last = int(rows[-1]["luta"])
        self.luta = last + 1 if rows[-1]["resultado"] == "V" else last
        self.lives_in_fight = 0 if rows[-1]["resultado"] == "V" else len(per[last])
        # retomando no meio de uma luta: continua de onde está (não espera a chefe ser curada)
        self.wait_heal = rows[-1]["resultado"] == "V"
        self.results = [r["resultado"] for r in rows][-200:]
        return [float(r["dano_na_chefe"]) for r in rows][-200:]

    # ---------------------------------------------------------------- ações
    def dodge(self, kind, toward):
        b = self.bot
        if kind == "jump":
            b.input(); b.tap("Jump", 3)
        elif kind == "dash_away":
            b.input(h=-toward); b.tap("Dash", 2)
        elif kind == "dash_through":
            b.input(h=toward); b.tap("Dash", 2)
        self.busy_until = self.t + DODGE_TIME
        self.next_dodge = self.t + 0.3

    # ---------------------------------------------------------------- ocorrências
    def close_occ(self):
        o = self.occ
        if o is None:
            return
        self.occ = None
        if is_intro(o["fam"]):
            return
        self.L.update(o)
        self.ev.write(json.dumps({"ep": self.ep, "t": round(o["t0"], 2), "fam": o["fam"], "mirror": o["mirror"],
                                  "def": o["def"], "dmg_pre": o["dmg_pre"], "first_hit": o["first_hit"],
                                  "punish": o["punish"], "window": o["window"], "hits_done": o["hits_done"],
                                  "dmg_win": o["dmg_win"], "dealt_win": o["dealt_win"], "dist": o["dist"]},
                                 separators=(",", ":")) + "\n")

    def open_occ(self, fam, dist):
        learn = not is_intro(fam)
        self.occ = {"fam": fam, "t0": self.t, "mirror": self.tr.mirror,
                    "def": self.L.choose_defense(fam) if learn else "auto", "reacted": False,
                    "punish": self.L.choose_punish(fam) if learn and (is_attack(fam) or is_idle(fam)) else 0,
                    "window": False, "hits_done": 0,
                    "dmg_pre": 0, "dmg_win": 0, "dealt_win": 0,
                    "first_hit": None, "dist": round(dist, 2)}

    # ---------------------------------------------------------------- episódios
    def start_episode(self, s):
        self.ep += 1
        self.ep_t0 = self.t
        self.ep_dmg = 0
        self.ep_dealt = 0
        self.vlife = s["player"]["maxhp"]

    def end_episode(self, result, boss_hp):
        """Fim de uma VIDA. "D" = vida virtual acabou (a chefe continua como está);
        "E" = vida durou demais (idem); "V" = chefe chegou a --win-hp: cura tudo e nova luta."""
        self.lives_in_fight += 1
        self.epw.writerow([self.ep, self.luta, result, round(self.t - self.ep_t0, 1), self.ep_dmg, self.ep_dealt,
                           boss_hp, time.strftime("%Y-%m-%d %H:%M:%S")])
        self.epf.flush()
        self.results = (self.results + [result])[-200:]
        self.dealt_hist = (self.dealt_hist + [self.ep_dealt])[-200:]
        now = time.strftime('%H:%M:%S')
        if result == "V":
            self.lives_per_fight = (self.lives_per_fight + [self.lives_in_fight])[-50:]
            print(("\n" if TTY else "") + f"  LUTA {self.luta} COMPLETA: chefe em {boss_hp} com {self.lives_in_fight} "
                  f"vida(s)  (última vida: {self.t - self.ep_t0:.0f}s, causou {self.ep_dealt})  [{now}]", flush=True)
            self.close_occ()
            self.tr = Tracker()
            self.bot.input()
            self.bot.heal(player=True, boss=True)    # só aqui a chefe é curada: nova luta
            self.luta += 1
            self.lives_in_fight = 0
            self.wait_heal = True
        else:
            word = "vida perdida" if result == "D" else "vida longa demais"
            print(("\n" if TTY else "") + f"  luta {self.luta}, vida {self.lives_in_fight}: {word}  "
                  f"({self.t - self.ep_t0:.0f}s, levou {self.ep_dmg}, causou {self.ep_dealt}, chefe em {boss_hp})  "
                  f"[{now}]", flush=True)
            self.bot.heal(player=True, boss=False)   # só o Penitente; a chefe segue igual
        self.ep_t0 = None

    # ---------------------------------------------------------------- passo
    def step(self, s):
        self.t = s["t"]
        dt = 0.0 if self.prev_t is None else max(0.0, min(0.2, self.t - self.prev_t))
        self.prev_t = self.t
        p, boss = s["player"], s.get("boss")

        if "dmg" not in p:
            sys.exit("\nO plugin está desatualizado (não envia o dano). Feche o jogo, rode  bash build.sh  e abra de novo.")

        dmg_total = p["dmg"]
        delta = 0 if self.last_dmg is None else max(0, dmg_total - self.last_dmg)
        self.last_dmg = dmg_total

        if not boss or boss.get("maxhp", 0) <= 0:
            self.bot.input()
            self.last_boss_hp = None
            if self.no_boss_since is None:
                self.no_boss_since = time.time()
            elif time.time() - self.no_boss_since > 15 and time.time() >= self.next_status:
                self.next_status = time.time() + 60
                print(("\r" if TTY else "") + "  Sem chefe na tela: leve o Penitente até a Crescencia e comece a luta. "
                      f"[{time.strftime('%H:%M:%S')}]", end="" if TTY else "\n", flush=True)
            return
        self.no_boss_since = None

        # dano causado na chefe (queda de hp; a cura do fim de luta é ignorada)
        dealt = 0
        if self.last_boss_hp is not None and boss["hp"] < self.last_boss_hp:
            dealt = self.last_boss_hp - boss["hp"]
        self.last_boss_hp = boss["hp"]

        if self.ep_t0 is None:
            # nova luta: espera a cura da chefe aparecer; nova vida na mesma luta: segue direto
            if self.wait_heal:
                if boss["hp"] / max(1, boss["maxhp"]) < 0.5:
                    # a cura pedida não apareceu em 5 s (jogo reiniciado, comando perdido): pede de novo
                    if getattr(self, "heal_wait_t", None) is None:
                        self.heal_wait_t = self.t
                    elif self.t - self.heal_wait_t > 5:
                        self.bot.heal(player=True, boss=True)
                        self.heal_wait_t = self.t
                    self.bot.input()
                    return
                self.wait_heal = False
                self.heal_wait_t = None
            self.start_episode(s)
            dealt = 0

        dx = boss["x"] - p["x"]
        toward = sign(dx) or 1.0
        dist = abs(dx)

        # --- ocorrência do golpe (família)
        a = main_anim(boss)
        ended, started = self.tr.update(a["clip"] if a else None, self.t)
        if ended:
            self.close_occ()
        if started:
            self.open_occ(self.tr.fam, dist)
        o = self.occ
        in_window = o is not None and o["punish"] > 0 and punish_window(self.tr.fam, self.tr.phase) \
            and o["hits_done"] < o["punish"]
        if o is not None and punish_window(self.tr.fam, self.tr.phase):
            o["window"] = True

        # --- contabiliza dano levado e causado
        self.ep_dealt += dealt
        if delta > 0:
            self.ep_dmg += delta
            self.vlife -= delta
            self.pk.note_damage(delta)
            # registro para estudar o fogo/perigos que ficam no chão (parkour)
            self.hz.write(json.dumps({
                "ep": self.ep, "t": round(self.t, 3), "dmg": delta, "fam": self.tr.fam, "fase": self.tr.phase,
                "desde": round(self.tr.since(self.t), 2), "boss_hp": boss["hp"],
                "pen": [round(p["x"], 2), round(p["y"], 2), round(p.get("vy", 0), 2)], "argola": p.get("ring"),
                "argolas": [[round(r[0] - p["x"], 2), round(r[1] - p["y"], 2), r[3]] for r in s.get("rings") or []][:8],
                "chefe": [round(boss["x"], 2), round(boss["y"], 2)],
                "perigos": [[h["name"][:28], round(h["x"] - p["x"], 2), round(h["y"] - p["y"], 2),
                             round(h["w"], 2), round(h["h"], 2)] for h in s.get("hazards", [])][:12]},
                ensure_ascii=False, separators=(",", ":")) + "\n")
        if o is not None:
            if o["window"]:
                o["dmg_win"] += delta
                o["dealt_win"] += dealt
            else:
                o["dmg_pre"] += delta
                if delta > 0 and o["first_hit"] is None:
                    o["first_hit"] = round(self.tr.since(self.t), 3)

        # --- fim de luta?
        if boss["hp"] <= args.win_hp:
            self.end_episode("V", boss["hp"]); return
        if self.vlife <= 0:
            self.end_episode("D", boss["hp"]); return
        if self.t - self.ep_t0 > args.max_episode:
            self.end_episode("E", boss["hp"]); return

        # --- parkour: fogo no chão e argolas na tela -> pendura (tem prioridade sobre tudo)
        if self.pk.step(s, self.t, dt):
            return

        # --- defesa aprendida para este golpe (tempo desde o início da ocorrência)
        cand = o["def"] if o else "auto"
        if cand != "auto" and not o["reacted"] and not o["window"]:
            kind, delay = cand.split("@")
            if self.tr.since(self.t) >= float(delay):
                self.dodge(kind, toward)
                o["reacted"] = True
                return

        if self.t < self.busy_until:
            return

        # --- punição aprendida (recovery / idle): anda até a chefe e bate N vezes
        if in_window:
            if dist > ATTACK_RANGE:
                self.bot.input(h=toward)
            elif self.t >= self.next_attack:
                self.bot.input(h=toward * 0.3)
                self.bot.tap("Attack", 2)
                self.next_attack = self.t + PUNISH_COOLDOWN
                o["hits_done"] += 1
            else:
                self.bot.input()
            return

        # --- esquiva genérica (só quando a defesa deste golpe ainda é "auto")
        if cand == "auto" and self.t >= self.next_dodge:
            for h in s.get("hazards", []):
                hx = abs(h["x"] - p["x"]) - h["w"] / 2
                bottom, top = h["y"] - h["h"] / 2, h["y"] + h["h"] / 2
                if hx < 1.2 and bottom < p["y"] + 2.0 and top > p["y"] - 0.5:
                    self.dodge("jump" if bottom < p["y"] + 0.8 else "dash_away", toward)
                    return

        # --- neutro: só mantém a distância (atacar é decisão da punição aprendida)
        h = 0.0
        if dist > KEEP_MAX:
            h = toward
        elif dist < KEEP_MIN:
            h = -toward
        self.bot.input(h=h)

    # ---------------------------------------------------------------- relatórios
    def periodic(self, s):
        now = time.time()
        if now >= self.next_save:
            self.next_save = now + 30
            self.L.save()
            self.L.export_attacks(args.attacks)
            self.ev.flush()
            self.hz.flush()
        if now >= self.next_report:
            self.next_report = now + 60
            self.write_report()
        if TTY:
            boss = s.get("boss")
            bt = f"chefe {boss['hp']}/{boss['maxhp']}" if boss else "sem chefe"
            vl = f"{max(0, self.vlife)}" if self.vlife is not None else "-"
            o = self.occ or {}
            print(f"\r[luta {self.ep}] vida {vl:>4} | {bt} | {str(o.get('fam', '-'))[:16]:16s} "
                  f"{self.tr.phase or '-':12s} def={o.get('def', ''):16s} pun={o.get('punish', '-')} "
                  f"| {''.join(self.results[-20:]):20s}", end="", flush=True)

    def write_report(self):
        r, dh = self.results, self.dealt_hist

        lpf = self.lives_per_fight

        def avg(xs):
            return f"{sum(xs) / len(xs):.0f}" if xs else "-"

        hours = (time.time() - self.wall0) / 3600
        lines = [
            f"Relatório do treino v2 (por golpe)  ({time.strftime('%Y-%m-%d %H:%M:%S')})",
            f"DANO MÉDIO NA CHEFE POR VIDA  últimas 20: {avg(dh[-20:])}   20 anteriores: {avg(dh[-40:-20])}"
            f"   melhor vida: {max(dh) if dh else '-':.0f}" if dh else "DANO MÉDIO NA CHEFE POR VIDA: -",
            f"VIDAS GASTAS POR LUTA (chefe cheia -> {args.win_hp})  últimas lutas: "
            f"{' '.join(str(x) for x in lpf[-15:]) or '-'}   média das últimas 5: {avg(lpf[-5:])}",
            f"Luta atual: {self.luta} (vida {self.lives_in_fight + 1})   vidas no total: {self.ep}   "
            f"tempo desta sessão: {hours:.2f} h   k = {args.k}",
            f"Últimas vidas (D=perdida, V=levou a chefe a {args.win_hp}, E=longa demais): {''.join(r[-40:])}",
            "",
            f"{'golpe':16s} {'visto':>6s} {'espelho':>7s} {'acerta em':>9s} {'melhor reação':>18s} {'levou/vez':>9s} "
            f"{'auto':>5s} | {'punição':>7s} {'causou/vez':>10s} {'levou/vez':>9s}",
        ]
        for name, d in sorted(self.L.data.items(), key=lambda kv: -kv[1]["seen"]):
            hit = f"{st.median(d['hit_offsets']):.2f}s" if d["hit_offsets"] else "nunca"
            best, mean = self.L.best_defense(name)
            a = d["defense"].get("auto")
            auto = f"{a['cost'] / a['n']:.0f}" if a and a["n"] else "-"
            pb, _ = self.L.best_punish(name)
            if pb is not None:
                ps = d["punish"][pb]
                pun = f"{pb} golpes"
                dealt = f"{ps['dealt'] / ps['n']:.0f}"
                taken = f"{ps['taken'] / ps['n']:.0f}"
            else:
                tried = sum(v["n"] for v in d["punish"].values())
                pun, dealt, taken = (f"({tried} t)" if tried else "-"), "-", "-"
            lines.append(f"{name[:16]:16s} {d['seen']:6d} {d['mirror']:7d} {hit:>9s} {best or 'auto':>18s} "
                         f"{(f'{mean:.0f}' if mean is not None else '-'):>9s} {auto:>5s} | {pun:>7s} {dealt:>10s} {taken:>9s}")
        lines += ["", self.pk.summary(), "", "acerta em = mediana do 1º acerto desde o início do golpe (anticipation).",
                  "punição = golpes na recovery/idle; custo = levou - k * causou."]
        with open(REPORT_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def close(self):
        self.close_occ()
        self.L.save()
        self.L.export_attacks(args.attacks)
        self.write_report()
        self.ev.close()
        self.hz.close()
        self.epf.close()


# ================================================================== principal
_next_heart = 0.0


DEMO_PATH = os.path.join(OUT, "demo.jsonl")
_demo = {"next": 0.0, "f": None, "was": False}


def record_demo(s):
    """Bot pausado (F8): grava o que VOCÊ faz (10x/s) para o bot aprender o parkour."""
    now = time.time()
    if not _demo["was"]:
        _demo["was"] = True
        print(f"\n  [F8] bot pausado: gravando sua demonstração em python/{DEMO_PATH}  [{time.strftime('%H:%M:%S')}]",
              flush=True)
    if now < _demo["next"]:
        return
    _demo["next"] = now + 0.1
    if _demo["f"] is None:
        _demo["f"] = open(DEMO_PATH, "a", encoding="utf-8")
    p, b = s["player"], s.get("boss") or {}
    a = main_anim(b) or {}
    fire = [h for h in s.get("hazards") or [] if h.get("w", 0) >= 3 and h.get("h", 9) <= 2]
    _demo["f"].write(json.dumps({
        "hora": time.strftime("%H:%M:%S"), "t": round(s["t"], 2),
        "pen": [round(p["x"], 2), round(p["y"], 2), round(p.get("vx", 0), 1), round(p.get("vy", 0), 1)],
        "anim": (p.get("anim") or {}).get("clip"), "held": s.get("held"), "argola": p.get("ring"),
        "chefe": [round(b.get("x", 0), 2), round(b.get("y", 0), 2), a.get("clip")],
        "fogo": len(fire), "fogo_y": round(min(h["y"] for h in fire), 2) if fire else None,
        "argolas": s.get("rings")}, ensure_ascii=False, separators=(",", ":")) + "\n")
    _demo["f"].flush()


def heartbeat():
    """Marca que o jogo está mandando estados (o treino_noturno.sh usa para detectar travamento)."""
    global _next_heart
    now = time.time()
    if now >= _next_heart:
        _next_heart = now + 5
        try:
            with open(HEART_PATH, "w") as f:
                f.write(f"{now:.0f}\n")
        except OSError:
            pass


def current_speed():
    try:
        with open(SPEED_PATH) as f:
            return float(f.read().strip())
    except (OSError, ValueError):
        return args.speed


def run_once(learner):
    with BlasBot(host=args.host, port=args.port, timeout=120) as bot:
        # Sem timeout: no menu o jogo não manda estado, e reconectar repetidamente no menu derruba o
        # jogo. Jogo travado é tratado pelo treino_noturno.sh (heartbeat parado -> fecha e relança).
        speed = current_speed()
        bot.god(True)
        bot.send(cmd="boss_floor", v=args.boss_floor)   # plugin antigo ignora
        bot.send(cmd="auto", v=True)                    # continua o save e vai à arena sozinho
        eixo = args.eixo_r2
        if eixo is None and os.path.exists(os.path.join(OUT, "eixo_r2.txt")):
            try:
                eixo = int(open(os.path.join(OUT, "eixo_r2.txt")).read().strip())
            except ValueError:
                eixo = None
        # sem eixo conhecido: -1 desliga a escrita de eixo (o R2 vai pelo Rewired, IsInputDown/Pressed)
        bot.send(cmd="set_axis", name="Engagement", v=eixo if eixo is not None else -1)
        bot.timescale(speed)
        bot.enable(True)
        tr = Trainer(bot, learner)
        print(f"Treinando a {speed}x. F8 no jogo pausa. Ctrl+C encerra. Relatório: python/{REPORT_PATH}  "
              f"[{time.strftime('%H:%M:%S')}]", flush=True)
        try:
            for s in bot.states():
                if s.get("type") != "state":
                    continue
                heartbeat()
                if not s.get("bot"):
                    if not _demo["was"]:
                        bot.timescale(1)   # você joga em velocidade normal
                    record_demo(s)     # pausado com F8: grava a demonstração
                    continue
                if _demo["was"]:
                    _demo["was"] = False
                    bot.timescale(speed)
                    print(f"\n  [F8] bot de volta  [{time.strftime('%H:%M:%S')}]", flush=True)
                tr.step(s)
                tr.periodic(s)
        finally:
            tr.close()
            # Mantém invencível ao sair: o bot solta o controle e a chefe continuaria batendo.
            # F10 no jogo desliga a invencibilidade quando você reassumir.
            print("\nO Penitente continua INVENCÍVEL (F10 no jogo desliga).", flush=True)


if __name__ == "__main__":
    if args.reset and os.path.isdir(OUT):
        shutil.rmtree(OUT)
        os.makedirs(OUT, exist_ok=True)
    learner = Learner(LEARN_PATH, reset=args.reset)
    while True:
        try:
            run_once(learner)
            break
        except KeyboardInterrupt:
            print("\nEncerrado. Aprendizado salvo.")
            break
        except (ConnectionError, socket.timeout, OSError) as e:
            print(f"\n{e}  Tentando reconectar em 10 s (o jogo fechou ou travou?)  [{time.strftime('%H:%M:%S')}]",
                  flush=True)
            time.sleep(10)

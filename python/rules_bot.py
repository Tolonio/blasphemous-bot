"""Controlador por regras (versão 0).

Usa attacks.json (gerado pelo analyze.py) para reagir a cada animação da
Crescencia, e tem uma esquiva genérica baseada nas hitboxes de perigo.

    python rules_bot.py                 # luta de verdade
    python rules_bot.py --god           # invencível, para testar as reações
    python rules_bot.py --speed 2

F8 no jogo liga/desliga o bot a qualquer momento. Ctrl+C aqui encerra.
"""
import argparse
import json
import os
import time
from blasbot import BlasBot

ap = argparse.ArgumentParser()
ap.add_argument("--god", action="store_true")
ap.add_argument("--speed", type=float, default=1.0)
args = ap.parse_args()

cfg = {}
if os.path.exists("attacks.json"):
    with open("attacks.json", encoding="utf-8") as f:
        cfg = json.load(f)
ATTACKS = cfg.get("attacks", {})
PARRY_BUTTON = cfg.get("parry_button")          # descobriremos qual é no jogo
KEEP_MIN, KEEP_MAX = cfg.get("keep_dist", [1.5, 3.5])
ATTACK_RANGE = cfg.get("attack_range", 2.6)
ATTACK_COOLDOWN = cfg.get("attack_cooldown", 0.55)   # "ataque só uma vez" (guia)
HEAL_BELOW = cfg.get("heal_below", 0.35)

def main_clip(boss):
    for a in (boss or {}).get("anims") or []:
        if a and a.get("clip"):
            return a["clip"]
    return None

def sign(x):
    return 1.0 if x > 0 else -1.0 if x < 0 else 0.0


class Brain:
    def __init__(self, bot):
        self.bot = bot
        self.clip, self.clip_t0, self.reacted = None, 0.0, False
        self.busy_until = 0.0          # trava o movimento durante esquivas
        self.hold_h = 0.0
        self.next_attack = 0.0
        self.next_dodge = 0.0
        self.next_heal = 0.0
        self.last_php = None
        self.hits_taken = 0
        self.log_t = 0.0

    def act(self, kind, toward):
        """Executa uma reação. toward = direção (+1/-1) do Penitente para o chefe."""
        b = self.bot
        if kind == "jump":
            b.tap("Jump", 3)                      # pulo simples, nada de pulo duplo
            self.busy_until = self.t + 0.35
        elif kind == "dash_away":
            self.hold_h = -toward
            b.input(h=self.hold_h); b.tap("Dash", 2)
            self.busy_until = self.t + 0.35
        elif kind == "dash_through":
            self.hold_h = toward
            b.input(h=self.hold_h); b.tap("Dash", 2)
            self.busy_until = self.t + 0.35
        elif kind == "parry" and PARRY_BUTTON:
            b.tap(PARRY_BUTTON, 2)
            self.busy_until = self.t + 0.3
        elif kind == "punish":
            self.next_attack = 0.0                 # libera um ataque imediato
        self.next_dodge = self.t + 0.3

    def step(self, s):
        self.t = s["t"]
        p, boss = s["player"], s["boss"]
        php, pmax = p["hp"], max(1, p["maxhp"])
        if self.last_php is not None and php < self.last_php:
            self.hits_taken += 1
        self.last_php = php

        if not boss:
            self.bot.input()
            return

        dx = boss["x"] - p["x"]
        toward = sign(dx) or 1.0
        dist = abs(dx)

        # 1) Reação específica à animação atual do chefe (attacks.json)
        clip = main_clip(boss)
        if clip != self.clip:
            self.clip, self.clip_t0, self.reacted = clip, self.t, False
        rule = ATTACKS.get(clip or "", {})
        reaction = rule.get("reaction", "ignore")
        if (not self.reacted and reaction != "ignore"
                and self.t - self.clip_t0 >= rule.get("delay", 0.0)
                and rule.get("min_dist", 0) <= dist <= rule.get("max_dist", 99)):
            self.act(reaction, toward)
            self.reacted = True
            return

        if self.t < self.busy_until:
            return  # no meio de uma esquiva: não mexe em nada

        # 2) Esquiva genérica: perigo perto e na altura do Penitente
        if self.t >= self.next_dodge:
            for h in s.get("hazards", []):
                hx = abs(h["x"] - p["x"]) - h["w"] / 2
                bottom, top = h["y"] - h["h"] / 2, h["y"] + h["h"] / 2
                if hx < 1.2 and bottom < p["y"] + 2.0 and top > p["y"] - 0.5:
                    if h.get("parry") and PARRY_BUTTON:
                        self.act("parry", toward)
                    elif bottom < p["y"] + 0.8:
                        self.act("jump", toward)
                    else:
                        self.act("dash_away", toward)
                    return

        # 3) Curar quando estiver seguro
        if php / pmax < HEAL_BELOW and self.t >= self.next_heal and not s.get("hazards"):
            self.bot.input(); self.bot.tap("Flask", 2)
            self.next_heal = self.t + 3.0
            return

        # 4) Neutro: manter distância e atacar uma vez por janela
        h = 0.0
        if dist > KEEP_MAX: h = toward
        elif dist < KEEP_MIN: h = -toward
        if dist <= ATTACK_RANGE and self.t >= self.next_attack and not s.get("hazards"):
            self.bot.input(h=toward * 0.3)       # vira para o chefe
            self.bot.tap("Attack", 2)
            self.next_attack = self.t + ATTACK_COOLDOWN
            return
        self.bot.input(h=h)

    def status(self, s):
        if s["ut"] - self.log_t < 1.0:
            return
        self.log_t = s["ut"]
        b = s["boss"]
        bt = f"{b['name'][:18]} {b['hp']}/{b['maxhp']}" if b else "sem chefe"
        print(f"\r[{s['t']:7.1f}] Penitente {s['player']['hp']}/{s['player']['maxhp']}  |  {bt}  "
              f"|  golpes levados {self.hits_taken}  |  {self.clip or '-'}          ", end="", flush=True)


with BlasBot() as bot:
    bot.god(args.god)
    bot.timescale(args.speed)
    bot.enable(True)
    brain = Brain(bot)
    print("Bot ligado. F8 no jogo desliga/religa. Ctrl+C para sair.")
    try:
        for s in bot.states():
            if s.get("type") != "state":
                continue
            if not s.get("bot"):
                continue          # usuário desligou com F8
            brain.step(s)
            brain.status(s)
    except KeyboardInterrupt:
        pass
    except ConnectionError as e:
        print(f"\n{e}")
    finally:
        bot.god(False)
    print("\nFim.")

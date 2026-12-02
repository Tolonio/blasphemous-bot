"""Parkour nas argolas: fugir do fogo no chão pendurando-se nas argolas mágicas.

O plugin manda  state["rings"] = [[x, y, raio, pegável], ...]  e  state["player"]["ring"] = pendurado?
No jogo não existe botão de agarrar: o Penitente se agarra sozinho ao encostar na argola
(habilidade MagicRingClimb). Então o bot só precisa chegar perto e pular na direção dela.

Enquanto houver argola pegável, o parkour tem prioridade:
  1. já pendurado            -> fica parado (não aperta nada) até as argolas sumirem;
  2. longe na horizontal     -> anda até ficar embaixo da argola mais acessível;
  3. perto                   -> pula (botão segurado = pulo alto), direcionando no ar;
  4. no ar, abaixo da argola -> segundo pulo (se o Penitente tiver pulo duplo).
Cada episódio (argolas apareceram -> sumiram) vai para training/parkour.jsonl.
"""
import json
import time

REACH_X = 1.2        # distância horizontal para começar o pulo
JUMP_FRAMES = 14     # quadros segurando o pulo (pulo alto)
AIR_JUMP_AFTER = 0.30  # segundos depois do pulo para tentar o pulo duplo
RETRY_AFTER = 1.1    # se não agarrou, tenta de novo depois disso
STEER_GAIN = 1.5     # direção no ar: h = ganho * dx (limitado a ±1)


def _clamp(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


class RingSeeker:
    def __init__(self, bot, log_path=None, enabled=True):
        self.bot = bot
        self.enabled = enabled
        self.log_path = log_path
        self.ep = None              # episódio de parkour atual
        self.jump_t = None
        self.air_jumped = False
        self.was_on = False
        self.total = {"episodios": 0, "tentativas": 0, "agarrou": 0, "dano": 0, "seg_pendurado": 0.0}

    @staticmethod
    def grabbable(s):
        return [r for r in s.get("rings") or [] if len(r) >= 4 and r[3]]

    def note_damage(self, delta):
        if self.ep is not None and delta > 0:
            self.ep["dano"] += delta
            self.ep["dano_pendurado" if self.was_on else "dano_no_chao"] += delta

    def _start(self, t, n):
        self.ep = {"inicio": round(t, 2), "argolas": n, "tentativas": 0, "agarrou": 0,
                   "seg_pendurado": 0.0, "dano": 0, "dano_pendurado": 0, "dano_no_chao": 0}
        self.jump_t = None

    def _finish(self, t):
        ep, self.ep = self.ep, None
        ep["fim"] = round(t, 2)
        ep["seg_pendurado"] = round(ep["seg_pendurado"], 2)
        self.total["episodios"] += 1
        for k in ("tentativas", "agarrou", "dano", "seg_pendurado"):
            self.total[k] += ep[k]
        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(dict(ep, hora=time.strftime("%H:%M:%S")), separators=(",", ":")) + "\n")
            except OSError:
                pass

    def step(self, s, t, dt):
        """Devolve True se o parkour assumiu o controle neste passo."""
        if not self.enabled:
            return False
        rings = self.grabbable(s)
        p = s["player"]
        on = bool(p.get("ring"))
        if not rings and not on:
            if self.ep is not None:
                self._finish(t)
            self.was_on = False
            return False
        if self.ep is None:
            self._start(t, len(rings))

        # 1) pendurado: não mexe em nada (o jogo mantém o Penitente na argola)
        if on:
            if not self.was_on:
                self.ep["agarrou"] += 1
            self.ep["seg_pendurado"] += dt
            self.was_on = True
            self.jump_t = None
            self.bot.input()
            return True
        self.was_on = False

        # argola mais acessível: acima (ou na altura) do Penitente, perto na horizontal
        px, py = p["x"], p["y"]
        above = [r for r in rings if r[1] >= py - 0.5] or rings
        rx, ry, _, _ = min(above, key=lambda r: abs(r[0] - px) + 0.5 * abs(r[1] - py))
        dx, dy = rx - px, ry - py
        toward = 1.0 if dx > 0 else -1.0

        # 3/4) no ar depois de um pulo: direciona e tenta o pulo duplo
        if self.jump_t is not None and t - self.jump_t < RETRY_AFTER:
            self.bot.input(h=_clamp(STEER_GAIN * dx))
            if not self.air_jumped and t - self.jump_t >= AIR_JUMP_AFTER and py < ry - 0.2:
                self.bot.tap("Jump", JUMP_FRAMES)
                self.air_jumped = True
            return True

        # 2) longe: anda até ficar embaixo
        if abs(dx) > REACH_X:
            self.bot.input(h=toward)
            return True

        # 3) perto: pula na direção da argola
        self.bot.input(h=_clamp(STEER_GAIN * dx))
        self.bot.tap("Jump", JUMP_FRAMES)
        self.jump_t = t
        self.air_jumped = False
        self.ep["tentativas"] += 1
        return True

    def summary(self):
        tt = self.total
        return (f"Parkour nas argolas: {tt['episodios']} vezes, {tt['tentativas']} pulos, agarrou {tt['agarrou']}, "
                f"{tt['seg_pendurado']:.0f}s pendurado, dano durante {tt['dano']}")

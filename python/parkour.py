"""Parkour nas argolas: fugir do fogo no chão pendurando-se nas argolas mágicas.

O plugin manda  state["rings"] = [[x, y, raio, pegável], ...]  e  state["player"]["ring"] = pendurado?
No jogo não existe botão de agarrar: o Penitente se agarra sozinho ao encostar na argola
(habilidade MagicRingClimb). Então o bot só precisa chegar perto e pular na direção dela.

O FOGO NO CHÃO (visto no jogo real): várias hitboxes "attackHit" de ~4 de largura e ~1,35 de
altura rente ao chão, cobrindo a arena; tira 45 de vida a cada ~0,4 s de quem está no chão.

Enquanto houver fogo no chão ou argola pegável, o parkour tem prioridade:
  1. já pendurado            -> fica parado (não aperta nada) até as argolas sumirem;
  2. longe na horizontal     -> anda até ficar embaixo da argola mais acessível;
  3. perto                   -> pula (botão segurado = pulo alto), direcionando no ar;
  4. no ar, abaixo da argola -> segundo pulo (se o Penitente tiver pulo duplo);
  5. fogo e nenhuma argola pegável -> GANCHO DO CHICOTE (R2 no controle; ação "Engagement" do jogo):
     segurando cima + direção da chefe, o Penitente lança a corrente e é puxado para o alto
     (animações Player_MA201_*_TiltUp_WHIP_WhipGrappling -> WhipPull -> Flying). Na queda, lança de
     novo (encadeia, como na demonstração do usuário). Se falhar GRAPPLE_GIVE_UP vezes seguidas no
     episódio, volta a pular sem parar.
Cada episódio (argolas apareceram -> sumiram) vai para training/parkour.jsonl.
"""
import json
import time

REACH_X = 1.2        # distância horizontal para começar o pulo
JUMP_FRAMES = 14     # quadros segurando o pulo (pulo alto)
AIR_JUMP_AFTER = 0.30  # segundos depois do pulo para tentar o pulo duplo
RETRY_AFTER = 1.1    # se não agarrou, tenta de novo depois disso
FIRE_MIN_W = 3.0     # largura mínima de uma hitbox de fogo no chão
FIRE_MAX_H = 2.0
FIRE_FLOOR_DY = 1.2  # hitbox com centro até isto acima do chão = fogo no chão
STEER_GAIN = 1.5     # direção no ar: h = ganho * dx (limitado a ±1)
GRAPPLE_BUTTON = "Engagement"  # R2 no controle (confirmar no log: "Você apertou: ...")
GRAPPLE_CHECK = 0.6          # segundos para ver a animação do gancho depois de apertar
GRAPPLE_COOLDOWN = 0.35
GRAPPLE_GIVE_UP = 5          # falhas seguidas no episódio -> volta a pular (com o eixo do R2 já confirmado)
# O R2 é um gatilho analógico: chega no vetor de eixos do InputSample, num índice que o jogo não
# nomeia. Enquanto não se sabe qual é, o bot testa um candidato por gancho (comando set_axis) e,
# quando o Penitente é puxado, salva o índice certo em AXIS_FILE.
AXIS_CANDIDATES = [i for i in range(1, 20) if i not in (0, 3)]   # 0/3 = mover horizontal/vertical
# No jogo real nenhum eixo 1..19 funcionou: o R2 é lido pelo Rewired (IsInputDown/IsInputPressed),
# que o plugin agora intercepta. A descoberta de eixo fica desligada.
AXIS_DISCOVERY = False
GRAPPLE_FRAMES = 6           # quadros segurando o R2
WEAPON_SLOTS = ["Weapon1", "Weapon2", "Weapon3"]   # o gancho só existe com o CHICOTE na mão
SWITCH_WAIT = 0.6            # segundos para a troca de arma aparecer na animação


def weapon_of(anim):
    """Arma na mão pela animação do Penitente: 'WHIP', outra (ex.: 'RAPIER') ou None (neutra)."""
    a = (anim or "").upper()
    if "WHIP" in a:
        return "WHIP"
    for w in ("RAPIER", "CENSER", "BLADE", "SWORD", "MEACULPA"):
        if w in a:
            return w
    return None


def _clamp(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


class RingSeeker:
    def __init__(self, bot, log_path=None, enabled=True, axis_file=None):
        self.bot = bot
        self.enabled = enabled
        self.log_path = log_path
        self.ep = None              # episódio de parkour atual
        self.jump_t = None
        self.air_jumped = False
        self.was_on = False
        self.floor_y = None         # altura do chão (menor y visto com o Penitente parado no chão)
        self.grapple_t = None       # quando apertou o gancho pela última vez (None = livre)
        self.grapple_counted = False
        self.grapple_fails = 0
        self.axis_file = axis_file
        self.axis_ok = None         # índice do eixo do R2 confirmado
        self.axis_try = 0           # próximo candidato a testar
        self.axis_cur = None        # índice enviado ao plugin agora
        if axis_file:
            try:
                self.axis_ok = int(open(axis_file).read().strip())
                self.axis_cur = self.axis_ok
            except (OSError, ValueError):
                pass
        self.whip_slot = None       # atalho de arma que equipa o chicote (descoberto na hora)
        self.slot_try = 0
        self.switch_t = None
        self.total = {"episodios": 0, "tentativas": 0, "agarrou": 0, "dano": 0, "seg_pendurado": 0.0,
                      "ganchos": 0, "ganchos_ok": 0}

    def floor_fire(self, s):
        """Quantas hitboxes de fogo há no chão (largas, baixas, rente ao chão)."""
        if self.floor_y is None:
            return 0
        n = 0
        for h in s.get("hazards") or []:
            if h.get("w", 0) >= FIRE_MIN_W and h.get("h", 9) <= FIRE_MAX_H and h["y"] - self.floor_y < FIRE_FLOOR_DY:
                n += 1
        return n

    @staticmethod
    def grabbable(s):
        return [r for r in s.get("rings") or [] if len(r) >= 4 and r[3]]

    def note_damage(self, delta):
        if self.ep is not None and delta > 0:
            self.ep["dano"] += delta
            self.ep["dano_pendurado" if self.was_on else "dano_no_chao"] += delta

    def _start(self, t, n, s, fire):
        p = s["player"]
        self.ep = {"inicio": round(t, 2), "argolas": n, "fogo": fire, "tentativas": 0, "agarrou": 0,
                   "pulos_no_fogo": 0, "trocas_de_arma": 0, "arma": weapon_of((p.get("anim") or {}).get("clip")),
                   "ganchos": 0, "ganchos_ok": 0, "seg_no_ar": 0.0, "seg_pendurado": 0.0, "dano": 0, "dano_pendurado": 0, "dano_no_chao": 0,
                   # diagnóstico: TODAS as argolas (pegável ou não) relativas ao Penitente no início
                   "argolas_todas": [[round(r[0] - p["x"], 2), round(r[1] - p["y"], 2), r[2], r[3]]
                                     for r in s.get("rings") or []][:10],
                   "chao_y": self.floor_y}
        self.jump_t = None
        self.grapple_t = None
        self.grapple_fails = 0

    def _finish(self, t):
        ep, self.ep = self.ep, None
        ep["fim"] = round(t, 2)
        ep["seg_pendurado"] = round(ep["seg_pendurado"], 2)
        self.total["episodios"] += 1
        ep["seg_no_ar"] = round(ep["seg_no_ar"], 2)
        for k in ("tentativas", "agarrou", "dano", "seg_pendurado", "ganchos", "ganchos_ok"):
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
        if not on and abs(p.get("vy", 0)) < 0.05 and (self.floor_y is None or p["y"] < self.floor_y + 0.3):
            self.floor_y = p["y"] if self.floor_y is None else min(self.floor_y, p["y"])
        fire = self.floor_fire(s)
        if not rings and not on and not fire:
            if self.ep is not None:
                self._finish(t)
            self.was_on = False
            return False
        if self.ep is None:
            self._start(t, len(rings), s, fire)
        self.ep["fogo"] = max(self.ep["fogo"], fire)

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

        # 5) fogo sem argola pegável: gancho do chicote, encadeando na queda
        if not rings:
            grounded = self.floor_y is not None and p["y"] < self.floor_y + 0.3 and abs(p.get("vy", 0)) < 0.5
            if not grounded:
                self.ep["seg_no_ar"] += dt
            anim = (p.get("anim") or {}).get("clip") or ""
            grappling = "MA201" in anim or "WhipGrappling" in anim or "WhipPull" in anim
            # o gancho só existe com o chicote: se a animação mostra outra arma, troca (descobre o atalho)
            wpn = weapon_of(anim)
            if self.switch_t is not None and wpn == "WHIP":
                self.whip_slot = WEAPON_SLOTS[self.slot_try % len(WEAPON_SLOTS)]
                self.switch_t = None
            if wpn is not None and wpn != "WHIP" and not grappling:
                if self.switch_t is None or t - self.switch_t > SWITCH_WAIT:
                    if self.switch_t is not None:
                        self.slot_try += 1               # esse atalho não era o chicote
                    slot = self.whip_slot or WEAPON_SLOTS[self.slot_try % len(WEAPON_SLOTS)]
                    if self.whip_slot and self.switch_t is not None:
                        self.whip_slot = None            # o atalho guardado parou de funcionar
                    self.bot.input()
                    self.bot.tap(slot, 3)
                    self.switch_t = t
                    self.ep["trocas_de_arma"] += 1
                return True
            if self.grapple_t is not None:
                if grappling and not self.grapple_counted:
                    self.ep["ganchos_ok"] += 1       # deu certo: o Penitente está sendo puxado
                    if AXIS_DISCOVERY and self.axis_ok is None and self.axis_cur is not None:
                        self.axis_ok = self.axis_cur     # achamos o eixo do R2: guarda para sempre
                        self.ep["eixo_r2"] = self.axis_ok
                        if self.axis_file:
                            try:
                                with open(self.axis_file, "w") as f:
                                    f.write(f"{self.axis_ok}\n")
                            except OSError:
                                pass
                    self.grapple_counted = True
                    self.grapple_fails = 0
                if t - self.grapple_t > GRAPPLE_CHECK and not grappling:
                    if not self.grapple_counted:
                        self.grapple_fails += 1      # apertou e nada aconteceu
                    self.grapple_t = None            # livre para o próximo
            limit = GRAPPLE_GIVE_UP if (self.axis_ok is not None or not AXIS_DISCOVERY) else len(AXIS_CANDIDATES) + 2
            if self.grapple_fails < limit:
                falling = p.get("vy", 0) < -1.0
                if self.grapple_t is None and not grappling and (grounded or falling):
                    boss = s.get("boss") or {}
                    side = 1.0 if boss.get("x", p["x"]) >= p["x"] else -1.0
                    if AXIS_DISCOVERY and self.axis_ok is None:   # descobrindo o eixo do R2: próximo candidato
                        self.axis_cur = AXIS_CANDIDATES[self.axis_try % len(AXIS_CANDIDATES)]
                        self.axis_try += 1
                        self.bot.send(cmd="set_axis", name="Engagement", v=self.axis_cur)
                        self.ep.setdefault("eixos_testados", []).append(self.axis_cur)
                    self.bot.input(h=0.7 * side, v=1.0)   # cima + diagonal para a chefe (TiltUp)
                    self.bot.tap(GRAPPLE_BUTTON, GRAPPLE_FRAMES)
                    self.grapple_t = t
                    self.grapple_counted = False
                    self.ep["ganchos"] += 1
                return True
            # gancho não funciona aqui: pula sem parar para ficar pouco no chão
            if grounded and (self.jump_t is None or t - self.jump_t > 0.15):
                self.bot.input()
                self.bot.tap("Jump", JUMP_FRAMES)
                self.jump_t = t
                self.ep["pulos_no_fogo"] += 1
            return True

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
        return (f"Parkour: eixo do R2 {self.axis_ok if self.axis_ok is not None else '? (testando)'} | "
                f"chicote no atalho {self.whip_slot or '?'} | ganchos certos {tt['ganchos_ok']}/{tt['ganchos']} | fogo/argolas: {tt['episodios']} vezes, {tt['tentativas']} pulos, agarrou {tt['agarrou']}, "
                f"{tt['seg_pendurado']:.0f}s pendurado, dano durante {tt['dano']}")

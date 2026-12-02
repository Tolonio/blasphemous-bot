"""Jogo falso para testar o trainer/fsm sem o Blasphemous 2.

Simula a chefe com golpes em fases (anticipation -> attack -> recovery) e idle:
- O golpe ACERTA no instante HIT (desde o início da anticipation) se o Penitente estiver
  perto e não estiver no meio de um pulo/dash (que dura DODGE_FR frames). Ou seja, só dá
  para esquivar reagindo durante a anticipation.
- Atacar a chefe só causa dano na recovery e no idle (e se estiver perto).
- Atacar durante anticipation/attack faz o Penitente levar um contra-ataque.
- BS201_ATK05 cobre o chão de fogo por 3 s (dano a cada 0,25 s no chão). Duas argolas aparecem
  junto: uma alcançável com 1 pulo, outra só com pulo duplo. Encostar nelas no ar = pendurado.

    python tests/fake_game.py --port 7790 --rate 10    # 10x mais rápido que o tempo real
"""
import argparse
import json
import random
import socket
import threading
import time

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=7790)
ap.add_argument("--rate", type=float, default=10.0, help="frames de jogo por frame real (aceleração)")
ap.add_argument("--no-rings", action="store_true", help="fogo no chão sem argolas")
args = ap.parse_args()

FPS = 60
DODGE_FR = 20            # 0,33 s de invencibilidade/deslocamento na esquiva
HIT_DMG, BOSS_HP = 60, 900
# golpe: (fases [(sufixo, duração)], instante do acerto desde o início, alcance)
MOVES = {
    "BS201_ATK01": ([("boss_anticipation", 0.50), ("boss_attack", 0.30), ("boss_recovery", 0.90)], 0.62, 4.0),
    "BS201_ATK02": ([("boss_anticipation", 0.70), ("boss_attackLoop", 0.40), ("boss_recovery", 0.70)], 0.85, 4.0),
    "BS201_ATK05": ([("boss_anticipation", 0.80), ("boss_attack", 3.00), ("boss_recovery", 0.80)], None, 0.0),
}
FIRE_DMG, FIRE_EVERY = 15, 0.25
JUMP_V, GRAVITY = 9.0, 25.0          # pulo: ~1,6 de altura; pulo duplo: ~2,8
RINGS = [(-2.5, 1.8), (2.5, 3.6)]    # relativo à chefe: (dx, altura)
GRAB_R = 0.9


def boss_script():
    """Sequência infinita de (clip, duração, família, instante_acerto)."""
    while True:
        yield "BS201_idle", 1.0, None, None
        fam = random.choice(["BS201_ATK01", "BS201_ATK02", "BS201_ATK01", "BS201_ATK02", "BS201_ATK05"])
        phases, hit, _ = MOVES[fam]
        mirror = random.random() < 0.3
        for suf, dur in phases:
            clip = f"{fam}_{suf}" + ("Mirror" if mirror and "attack" not in suf else "")
            yield clip, dur, fam, hit


def serve(c):
    st = {"px": 0.0, "py": 0.0, "vy": 0.0, "air_jumps": 1, "ring": None, "bx": 3.0, "bhp": BOSS_HP, "dmg": 0,
          "h": 0.0, "v": 0.0, "grapple": 0, "pull_until": -1.0, "weapon": "Rapier", "eng_axis": -1, "dodge": 0, "god": False, "atk": 0, "jump": 0, "next_fire": 0.0}
    buf, t = b"", 0.0
    c.setblocking(False)
    c.sendall(b'{"type":"hello"}\n')
    script = boss_script()
    clip, dur, fam, hit = next(script)
    clip_t0 = occ_t0 = 0.0
    hit_done = False
    while True:
        try:
            chunk = c.recv(4096)
            if not chunk:
                return
            buf += chunk
        except BlockingIOError:
            pass
        except OSError:
            return
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            m = json.loads(line)
            cmd = m["cmd"]
            if cmd == "input":
                st["h"] = m.get("h", 0)
                st["v"] = m.get("v", 0)
            elif cmd == "tap" and m["button"] == "Jump":
                st["jump"] += 1
            elif cmd == "tap" and m["button"] in ("Weapon1", "Weapon2", "Weapon3"):
                st["weapon"] = "WHIP" if m["button"] == "Weapon2" else "Rapier"   # chicote no atalho 2
            elif cmd == "tap" and m["button"] == "Engagement":
                st["grapple"] += 1
            elif cmd == "tap" and m["button"] == "Dash":
                st["dodge"] = DODGE_FR
            elif cmd == "tap" and m["button"] == "Attack":
                st["atk"] += 1
            elif cmd == "set_axis":
                st["eng_axis"] = m.get("v", -1)
            elif cmd == "heal":
                st["bhp"] = BOSS_HP
        # ---- física
        t += 1 / FPS
        fire_on = fam == "BS201_ATK05" and "attack" in clip
        rings = [(st["bx"] + rx, ry) for rx, ry in RINGS] \
            if fam == "BS201_ATK05" and "recovery" not in clip and not args.no_rings else []
        # pulo / argola
        while st["jump"] > 0:
            st["jump"] -= 1
            if st["ring"] is not None:                     # pular solta da argola
                st["ring"] = None; st["vy"] = JUMP_V * 0.6
            elif st["py"] <= 0.0:
                st["vy"] = JUMP_V; st["dodge"] = DODGE_FR; st["air_jumps"] = 1
            elif st["air_jumps"] > 0:
                st["vy"] = JUMP_V; st["air_jumps"] -= 1
        # gancho do chicote (R2/Engagement) com cima: puxa o Penitente para o alto em direção à chefe
        while st["grapple"] > 0:
            st["grapple"] -= 1
            if st["v"] > 0.5 and st["ring"] is None and st["weapon"] == "WHIP" and st["eng_axis"] == 7:
                st["vy"] = 11.0
                st["pull_until"] = t + 0.45
                st["h"] = 1.0 if st["bx"] >= st["px"] else -1.0
        if st["ring"] is not None and not rings:
            st["ring"] = None                              # argolas sumiram: cai
        if st["ring"] is None:
            st["px"] += st["h"] * 5 / FPS
            st["vy"] -= GRAVITY / FPS
            st["py"] = max(0.0, st["py"] + st["vy"] / FPS)
            if st["py"] <= 0.0:
                st["vy"] = 0.0
            for i, (rx, ry) in enumerate(rings):
                if st["py"] > 0.2 and ((st["px"] - rx) ** 2 + (st["py"] + 1.0 - ry) ** 2) ** 0.5 < GRAB_R:
                    st["ring"] = i; st["px"], st["py"], st["vy"] = rx, ry - 1.0, 0.0
        st["dodge"] = max(0, st["dodge"] - 1)
        if fire_on and st["ring"] is None and st["py"] < 0.3 and t >= st["next_fire"]:
            st["dmg"] += FIRE_DMG
            st["next_fire"] = t + FIRE_EVERY
        near = abs(st["bx"] - st["px"]) < 2.8
        while st["atk"] > 0:
            st["atk"] -= 1
            vulnerable = fam is None or "recovery" in clip
            if near and vulnerable:
                st["bhp"] = max(0, st["bhp"] - 30)
            elif near:
                st["dmg"] += 15                    # contra-ataque por atacar na hora errada
        if fam and hit is not None and not hit_done and t - occ_t0 >= hit:
            hit_done = True
            if abs(st["bx"] - st["px"]) < MOVES[fam][2] and st["dodge"] == 0:
                st["dmg"] += HIT_DMG
        if t - clip_t0 >= dur:
            prev_fam = fam
            clip, dur, fam, hit = next(script)
            clip_t0 = t
            if fam != prev_fam or "anticipation" in clip:
                occ_t0, hit_done = t, False
        s = {"type": "state", "t": round(t, 4), "ut": time.time(), "ts": 1, "bot": True,
             "player": {"anim": {"clip": "Player_MA201_MidAir_TiltUp_WHIP_WhipPull_NoChain"
                                 if t < st["pull_until"] else "Player_IdleWieldingLightWeapon_" + st["weapon"]},
                        "x": st["px"], "y": st["py"], "vx": st["h"] * 5, "vy": st["vy"], "hp": 270, "maxhp": 270,
                        "dmg": st["dmg"], "ring": st["ring"] is not None},
             "rings": [[rx, ry, 0.5, 1] for rx, ry in rings],
             "boss": {"name": "BS201", "x": st["bx"], "y": 0, "hp": st["bhp"], "maxhp": BOSS_HP,
                      "anims": [{"clip": "Empty Anim", "nt": 0}, {"clip": clip, "nt": (t - clip_t0) / dur}]},
             # fogo como no jogo real: hitboxes attackHit 4 x 1,35 rente ao chão, cobrindo a arena
             "hazards": [{"name": "attackHit", "x": st["bx"] + k * 3.95, "y": 0.19, "w": 4, "h": 1.35,
                          "parry": False} for k in range(-4, 5)] if fire_on else []}
        try:
            c.sendall((json.dumps(s) + "\n").encode())
        except OSError:
            return
        time.sleep(1 / FPS / args.rate)


srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", args.port))
srv.listen(1)
while True:
    conn, _ = srv.accept()
    threading.Thread(target=serve, args=(conn,), daemon=True).start()

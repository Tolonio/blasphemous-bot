"""Jogo falso para testar o trainer/fsm sem o Blasphemous 2.

Simula a chefe com golpes em fases (anticipation -> attack -> recovery) e idle:
- O golpe ACERTA no instante HIT (desde o início da anticipation) se o Penitente estiver
  perto e não estiver no meio de um pulo/dash (que dura DODGE_FR frames). Ou seja, só dá
  para esquivar reagindo durante a anticipation.
- Atacar a chefe só causa dano na recovery e no idle (e se estiver perto).
- Atacar durante anticipation/attack faz o Penitente levar um contra-ataque.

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
args = ap.parse_args()

FPS = 60
DODGE_FR = 20            # 0,33 s de invencibilidade/deslocamento na esquiva
HIT_DMG, BOSS_HP = 60, 900
# golpe: (fases [(sufixo, duração)], instante do acerto desde o início, alcance)
MOVES = {
    "BS201_ATK01": ([("boss_anticipation", 0.50), ("boss_attack", 0.30), ("boss_recovery", 0.90)], 0.62, 4.0),
    "BS201_ATK02": ([("boss_anticipation", 0.70), ("boss_attackLoop", 0.40), ("boss_recovery", 0.70)], 0.85, 4.0),
}


def boss_script():
    """Sequência infinita de (clip, duração, família, instante_acerto)."""
    while True:
        yield "BS201_idle", 1.0, None, None
        fam = random.choice(list(MOVES))
        phases, hit, _ = MOVES[fam]
        mirror = random.random() < 0.3
        for suf, dur in phases:
            clip = f"{fam}_{suf}" + ("Mirror" if mirror and "attack" not in suf else "")
            yield clip, dur, fam, hit


def serve(c):
    st = {"px": 0.0, "bx": 3.0, "bhp": BOSS_HP, "dmg": 0, "h": 0.0, "dodge": 0, "god": False, "atk": 0}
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
            elif cmd == "tap" and m["button"] in ("Jump", "Dash"):
                st["dodge"] = DODGE_FR
            elif cmd == "tap" and m["button"] == "Attack":
                st["atk"] += 1
            elif cmd == "heal":
                st["bhp"] = BOSS_HP
        # ---- física
        t += 1 / FPS
        st["px"] += st["h"] * 5 / FPS
        st["dodge"] = max(0, st["dodge"] - 1)
        near = abs(st["bx"] - st["px"]) < 2.8
        while st["atk"] > 0:
            st["atk"] -= 1
            vulnerable = fam is None or "recovery" in clip
            if near and vulnerable:
                st["bhp"] = max(0, st["bhp"] - 30)
            elif near:
                st["dmg"] += 15                    # contra-ataque por atacar na hora errada
        if fam and not hit_done and t - occ_t0 >= hit:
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
             "player": {"x": st["px"], "y": 0, "vx": st["h"] * 5, "hp": 270, "maxhp": 270, "dmg": st["dmg"]},
             "boss": {"name": "BS201", "x": st["bx"], "y": 0, "hp": st["bhp"], "maxhp": BOSS_HP,
                      "anims": [{"clip": "Empty Anim", "nt": 0}, {"clip": clip, "nt": (t - clip_t0) / dur}]},
             "hazards": []}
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

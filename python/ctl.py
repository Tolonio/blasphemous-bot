"""Comandos curtos para operar o bot pelo terminal (feito para o Claude Code usar).

Cada comando conecta, faz uma coisa, imprime texto compacto e desconecta.

    python ctl.py estado                 # uma foto do jogo (Penitente, chefe, distância, perigos)
    python ctl.py observar 5             # 5 s de linhas compactas (~10 por segundo)
    python ctl.py acao jump|dash_away|dash_through|attack|left|right|flask
    python ctl.py velocidade 3
    python ctl.py curar                  # cura Penitente e chefe
    python ctl.py live                   # lê training/fsm_live.json (não conecta; seguro com o bot rodando)

O plugin aceita UM cliente por vez: conectar derruba quem estiver conectado.
Por isso, se fsm_bot/trainer/rules_bot estiver rodando, os comandos que conectam
recusam (use --forcar para derrubar mesmo assim).
"""
import argparse
import json
import os
import sys
import time

from blasbot import BlasBot, main_anim

RUNNERS = ("fsm_bot.py", "trainer.py", "rules_bot.py", "record.py", "test_input.py")


def other_runner():
    """Procura um processo 'python <script de luta>.py' (Linux: /proc; outros SOs: não checa)."""
    if not os.path.isdir("/proc"):
        return None
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
        except OSError:
            continue
        if len(argv) >= 2 and os.path.basename(argv[0]).startswith("python"):
            script = next((a for a in argv[1:] if not a.startswith("-")), "")
            if os.path.basename(script) in RUNNERS:
                return f"pid {pid}: {' '.join(argv)}"
    return None



def summarize(s):
    p, b = s["player"], s.get("boss")
    d = {"t": round(s["t"], 2), "ts": s.get("ts"), "bot": s.get("bot"),
         "pen": {"x": p["x"], "y": p["y"], "vx": p.get("vx"), "hp": f"{p['hp']}/{p['maxhp']}",
                 "dmg": p.get("dmg"), "anim": (p.get("anim") or {}).get("clip")}}
    if b:
        a = main_anim(b) or {}
        d["chefe"] = {"nome": b["name"], "x": b["x"], "y": b["y"], "hp": f"{b['hp']}/{b['maxhp']}",
                      "clip": a.get("clip"), "nt": a.get("nt"), "len": a.get("len")}
        d["dist"] = round(abs(b["x"] - p["x"]), 2)
    else:
        d["chefe"] = None
    d["perigos"] = [{"nome": h["name"][:24], "dx": round(h["x"] - p["x"], 2), "dy": round(h["y"] - p["y"], 2),
                     "w": h["w"], "h": h["h"], "parry": h.get("parry")} for h in s.get("hazards", [])]
    return d


def line(s):
    p, b = s["player"], s.get("boss")
    a = main_anim(b) or {}
    dist = abs(b["x"] - p["x"]) if b else -1
    hz = len(s.get("hazards", []))
    return (f"t={s['t']:.2f} hp={p['hp']} dmg={p.get('dmg', '-')} dist={dist:.2f} "
            f"chefe={b['hp'] if b else '-'} clip={a.get('clip', '-')} nt={a.get('nt', 0):.2f} perigos={hz}")


def states(bot, seconds):
    t_end = time.time() + seconds
    for s in bot.states():
        if s.get("type") == "state":
            yield s
        if time.time() >= t_end:
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["estado", "observar", "acao", "velocidade", "curar", "live"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--forcar", action="store_true")
    args = ap.parse_args()

    if args.cmd == "live":
        path = os.path.join("training", "fsm_live.json")
        if not os.path.exists(path):
            sys.exit("Sem training/fsm_live.json (o fsm_bot.py ainda não rodou).")
        print(open(path, encoding="utf-8").read())
        return

    other = other_runner()
    if other and not args.forcar:
        sys.exit(f"Outro script está conectado ao jogo ({other.strip()}).\n"
                 "Use  python ctl.py live  ou leia python/training/*, ou passe --forcar.")

    try:
        run(args)
    except TimeoutError:
        sys.exit("Conectei, mas o jogo não mandou estado em 5 s: o Penitente não está em jogo "
                 "(menu, tela de carregamento ou pausa).")
    except ConnectionError as e:
        sys.exit(str(e))


def run(args):
    with BlasBot(timeout=10) as bot:
        bot.sock.settimeout(5)
        if args.cmd == "estado":
            for s in states(bot, 0.3):
                last = s
            print(json.dumps(summarize(last), ensure_ascii=False))
        elif args.cmd == "observar":
            secs, next_t = float(args.arg or 3), 0.0
            for s in states(bot, secs):
                if s["ut"] >= next_t:
                    next_t = s["ut"] + 0.1
                    print(line(s))
        elif args.cmd == "velocidade":
            bot.timescale(float(args.arg or 1))
            time.sleep(0.2)
            print(f"velocidade pedida: {args.arg}x (volta a 1x quando este comando desconecta;"
                  " use --speed nos bots para manter)")
        elif args.cmd == "curar":
            bot.heal(player=True, boss=True)
            time.sleep(0.2)
            print("curado")
        elif args.cmd == "acao":
            first = next(states(bot, 2))
            b = first.get("boss")
            toward = 1.0 if not b or b["x"] >= first["player"]["x"] else -1.0
            bot.enable(True)
            act = args.arg
            if act == "jump":
                bot.tap("Jump", 3)
            elif act == "dash_away":
                bot.input(h=-toward); bot.tap("Dash", 2)
            elif act == "dash_through":
                bot.input(h=toward); bot.tap("Dash", 2)
            elif act == "attack":
                bot.input(h=toward * 0.3); bot.tap("Attack", 2)
            elif act == "flask":
                bot.tap("Flask", 2)
            elif act in ("left", "right"):
                bot.input(h=-1 if act == "left" else 1)
            else:
                sys.exit(f"ação desconhecida: {act}")
            print(line(first))
            next_t = 0.0
            for s in states(bot, 0.8):
                if s["ut"] >= next_t:
                    next_t = s["ut"] + 0.1
                    print(line(s))
            bot.release()


if __name__ == "__main__":
    main()

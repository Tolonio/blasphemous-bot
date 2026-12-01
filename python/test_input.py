"""Teste rápido: confere se o bot consegue ler o jogo e mexer o Penitente.
Fique num lugar seguro (sem inimigos) antes de rodar."""
import time
from blasbot import BlasBot

with BlasBot() as bot:
    states = bot.states()
    s = next(states)
    print("Conectado! Inputs do jogo:", (bot.hello or {}).get("inputs"))
    print("Penitente em", s["player"]["x"], s["player"]["y"], "vida", s["player"]["hp"], "/", s["player"]["maxhp"])
    print("Chefe:", s["boss"]["name"] if s["boss"] else "nenhum")

    bot.enable(True)
    passos = [
        ("andar para a direita", dict(h=1), 1.0),
        ("andar para a esquerda", dict(h=-1), 1.0),
        ("parado", dict(), 0.5),
    ]
    for nome, kw, dur in passos:
        print("->", nome)
        x0 = s["player"]["x"]
        bot.input(**kw)
        t0 = time.time()
        while time.time() - t0 < dur:
            s = next(states)
        print(f"   deslocou {s['player']['x'] - x0:+.2f}")

    for b in ["Jump", "Attack", "Dash"]:
        print("-> tap", b)
        y0 = s["player"]["y"]
        bot.tap(b, frames=3)
        t0, ymax = time.time(), y0
        clips = set()
        while time.time() - t0 < 1.0:
            s = next(states)
            ymax = max(ymax, s["player"]["y"])
            if s["player"]["anim"]:
                clips.add(s["player"]["anim"]["clip"])
        print(f"   subiu {ymax - y0:+.2f}  animações: {sorted(clips)}")

    bot.input()
    print("\nSe o Penitente andou, pulou, atacou e deu dash: a injeção de input funciona!")

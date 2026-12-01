"""Grava a luta (estado do jogo a cada frame) em recordings/*.jsonl.

Use enquanto VOCÊ luta contra a Crescencia (ou com --god para ficar invencível
e só observar os ataques). Mostra na tela cada ataque novo que ela faz.

    python record.py              # grava normal
    python record.py --god        # Penitente invencível (vida sempre cheia)
    python record.py --god --speed 2

Ctrl+C para parar.
"""
import argparse
import json
import os
import time
from blasbot import BlasBot

ap = argparse.ArgumentParser()
ap.add_argument("--god", action="store_true", help="vida do Penitente sempre cheia")
ap.add_argument("--speed", type=float, default=1.0, help="velocidade do jogo")
args = ap.parse_args()

os.makedirs("recordings", exist_ok=True)
path = os.path.join("recordings", time.strftime("luta_%Y%m%d_%H%M%S.jsonl"))


def main_clip(boss):
    """Animação 'principal' do chefe: a do primeiro animator ativo."""
    for a in (boss or {}).get("anims") or []:
        if a and a.get("clip"):
            return a["clip"]
    return None


with BlasBot() as bot, open(path, "w", encoding="utf-8") as f:
    bot.god(args.god)
    bot.timescale(args.speed)
    print(f"Gravando em {path}  (Ctrl+C para parar)")
    last_clip, last_php, n = None, None, 0
    seen = {}
    try:
        for s in bot.states(latest_only=False):
            if s.get("type") != "state":
                continue
            f.write(json.dumps(s, separators=(",", ":")) + "\n")
            n += 1
            boss = s.get("boss")
            clip = main_clip(boss)
            if clip and clip != last_clip:
                seen[clip] = seen.get(clip, 0) + 1
                dx = boss["x"] - s["player"]["x"]
                flag = "  <-- NOVO" if seen[clip] == 1 else ""
                print(f"[{s['t']:8.2f}] {boss['name'][:20]:20s} hp {boss['hp']:5d}/{boss['maxhp']:<5d} "
                      f"dist {dx:+6.1f}  {clip}{flag}")
                last_clip = clip
            php = s["player"]["hp"]
            if last_php is not None and php < last_php:
                hz = ", ".join(h["name"] for h in s.get("hazards", [])[:3])
                print(f"           !!! levou {last_php - php} de dano  (perigos: {hz})")
            last_php = php
    except KeyboardInterrupt:
        pass
    except ConnectionError as e:
        print(f"\n{e}")
    finally:
        bot.god(False)

print(f"\n{n} estados gravados em {path}")
print("Animações do chefe vistas:", len(seen))
for c, k in sorted(seen.items(), key=lambda kv: -kv[1]):
    print(f"  {k:4d}x  {c}")

"""Monta o catálogo de ataques do chefe a partir das gravações.

    python analyze.py                       # usa todas as gravações
    python analyze.py recordings/luta_X.jsonl

Para cada animação do chefe mostra: quantas vezes apareceu, duração média,
distância típica do Penitente, quantas vezes ela te acertou e quais
hitboxes (perigos) aparecem durante ela. Gera/atualiza attacks.json,
onde você (ou eu) define a reação do bot para cada ataque.
"""
import glob
import json
import os
import statistics as st
import sys
from collections import defaultdict

files = sys.argv[1:] or sorted(glob.glob("recordings/*.jsonl"))
if not files:
    sys.exit("Nenhuma gravação encontrada. Rode record.py primeiro.")


def main_clip(boss):
    for a in (boss or {}).get("anims") or []:
        if a and a.get("clip"):
            return a["clip"]
    return None


stats = defaultdict(lambda: {"count": 0, "durs": [], "dist": [], "hits": 0, "dmg": 0,
                             "hazards": defaultdict(int), "parry": 0, "hz_frames": 0,
                             "hz_low": 0, "hz_high": 0})

for path in files:
    cur, t_start, last_php = None, None, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = json.loads(line)
            boss = s.get("boss")
            clip = main_clip(boss)
            t = s["t"]
            if clip != cur:
                if cur and t_start is not None:
                    stats[cur]["durs"].append(t - t_start)
                cur, t_start = clip, t
                if clip:
                    stats[clip]["count"] += 1
                    stats[clip]["dist"].append(boss["x"] - s["player"]["x"])
            if not cur:
                last_php = s["player"]["hp"]
                continue
            d = stats[cur]
            py = s["player"]["y"]
            for h in s.get("hazards", []):
                d["hazards"][h["name"]] += 1
                d["hz_frames"] += 1
                d["parry"] += 1 if h.get("parry") else 0
                # perigo baixo (passa por baixo -> pular) ou alto (dash por baixo)
                if h["y"] - h["h"] / 2 < py + 1.0:
                    d["hz_low"] += 1
                else:
                    d["hz_high"] += 1
            php = s["player"]["hp"]
            if last_php is not None and php < last_php:
                d["hits"] += 1
                d["dmg"] += last_php - php
            last_php = php

print(f"{'animação':40s} {'vezes':>5s} {'dur(s)':>7s} {'dist':>6s} {'acertos':>7s} {'%aparável':>9s} {'baixo/alto':>10s}  perigos")
rows = sorted(stats.items(), key=lambda kv: -kv[1]["count"])
for clip, d in rows:
    dur = st.mean(d["durs"]) if d["durs"] else 0
    dist = st.median(d["dist"]) if d["dist"] else 0
    pp = 100 * d["parry"] / d["hz_frames"] if d["hz_frames"] else 0
    hz = ", ".join(n for n, _ in sorted(d["hazards"].items(), key=lambda kv: -kv[1])[:3])
    print(f"{clip[:40]:40s} {d['count']:5d} {dur:7.2f} {dist:+6.1f} {d['hits']:7d} {pp:8.0f}% "
          f"{d['hz_low']:>4d}/{d['hz_high']:<5d}  {hz}")

# Atualiza attacks.json sem apagar reações já definidas
cfg_path = "attacks.json"
cfg = {}
if os.path.exists(cfg_path):
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
attacks = cfg.setdefault("attacks", {})
for clip, d in rows:
    if clip not in attacks:
        guess = "ignore"
        if d["hits"] > 0 or d["hz_frames"] > 0:
            guess = "jump" if d["hz_low"] >= d["hz_high"] else "dash_away"
        attacks[clip] = {
            "reaction": guess,          # ignore | jump | dash_away | dash_through | parry | punish
            "delay": 0.0,               # segundos após o início da animação
            "min_dist": 0.0, "max_dist": 99.0,   # só reage se o chefe estiver nesta faixa
            "_visto": d["count"], "_acertos": d["hits"],
        }
cfg.setdefault("_ajuda", "reaction: ignore | jump | dash_away | dash_through | parry | punish. "
               "delay em segundos de jogo a partir do início da animação.")
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2, ensure_ascii=False)
print(f"\n{cfg_path} atualizado com {len(attacks)} animações.")

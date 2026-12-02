#!/usr/bin/env bash
# Copia o save do backup-save para o prefixo do Proton (so se a Steam Cloud nao trouxer a campanha).
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
SRC="$(ls -d "$ROOT"/backup-save/2* | sort | tail -1)"
for base in "$HOME/.local/share/Steam" "$HOME/.steam/steam" "$HOME/.steam/root" "$HOME/snap/steam/common/.local/share/Steam" "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam" "$HOME/.var/app/com.valvesoftware.Steam/data/Steam"; do
  D="$base/steamapps/compatdata/2114740/pfx/drive_c/users/steamuser/AppData/LocalLow/The Game Kitchen/Blasphemous 2"
  [ -d "$base/steamapps/compatdata/2114740/pfx" ] && DEST="$D" && break
done
[ -z "$DEST" ] && { echo "Abra o jogo uma vez antes."; exit 1; }
echo "De:   $SRC"; echo "Para: $DEST"; read -p "Continuar? (s/n) " r; [ "$r" = "s" ] || exit 0
[ -d "$DEST" ] && cp -r "$DEST" "$ROOT/backup-save/antes_de_restaurar_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$DEST" && cp -r "$SRC/." "$DEST/"
echo "Save restaurado."

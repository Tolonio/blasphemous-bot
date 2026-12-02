#!/usr/bin/env bash
# Treino a noite toda, sem você por perto.
#
#   bash treino_noturno.sh start     # começa em segundo plano (pode fechar o terminal)
#   bash treino_noturno.sh status    # está rodando? últimas linhas do log
#   bash treino_noturno.sh stop      # para tudo (o aprendizado fica salvo)
#
# O que ele faz:
# - Impede o notebook de suspender (inclusive ao fechar a tampa) e ignora um toque no botão de
#   ligar (systemd-inhibit), só enquanto o treino roda. Segurar o botão ~4 s ainda desliga.
#   Nenhuma configuração do sistema é alterada.
# - Roda python/trainer.py (3x) com log em python/training/trainer.log.
# - Watchdog a cada 30 s:
#     * jogo fechou/crashou  -> relança pela Steam;
#     * jogo travado (aberto, mas sem estado por 10 min depois de ter mandado) -> fecha e relança;
#     * 2 crashes em 1 h     -> passa para 2x (python/training/speed.txt);
#     * trainer morreu       -> reinicia.
#   Depois de relançar, o plugin (modo automático, arquivo Modding/config/BlasBot_auto.txt) aperta
#   "Continuar" no menu e teleporta o Penitente até a arena da Crescencia. F6 no jogo desliga.
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/python"
TR="$PY/training"
LOG="$TR/trainer.log"
PIDF="$TR/noturno.pid"
GAME_RE='[B]lasphemous 2\.exe'
STEAM_URL="steam://rungameid/2114740"
HANG_SECS=600
mkdir -p "$TR"

log() { echo "[noturno $(date '+%F %T')] $*"; }
game_running() { pgrep -f "$GAME_RE" >/dev/null; }
launch_game() { log "abrindo o jogo pela Steam"; (setsid flatpak run com.valvesoftware.Steam "$STEAM_URL" >/dev/null 2>&1 &); }
heartbeat() { cat "$TR/heartbeat" 2>/dev/null || echo 0; }

GAME_CFG="$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/Blasphemous 2/Modding/config"

run() {
  echo $$ > "$PIDF"
  log "início (pid $$). Suspensão bloqueada enquanto isto roda."
  # modo automático do plugin: no menu aperta Continuar e teleporta o Penitente até a arena
  mkdir -p "$GAME_CFG" 2>/dev/null && echo ligado > "$GAME_CFG/BlasBot_auto.txt"
  local tpid=0 last_launch=0 was_running=0 crashes=()
  trap 'log "parando"; [ "$tpid" -gt 0 ] && kill -INT "$tpid" 2>/dev/null; wait "$tpid" 2>/dev/null; exit 0' TERM INT
  while true; do
    now=$(date +%s)
    # trainer vivo?
    if [ "$tpid" -eq 0 ] || ! kill -0 "$tpid" 2>/dev/null; then
      log "iniciando trainer"
      (cd "$PY" && exec python3 -u trainer.py --speed 3) &
      tpid=$!
    fi
    # jogo aberto?
    if game_running; then
      was_running=1
      hb=$(heartbeat)
      if [ "$hb" -gt "$last_launch" ] && [ $((now - hb)) -gt $HANG_SECS ]; then
        log "jogo sem responder há $(((now - hb) / 60)) min: fechando para relançar"
        pkill -f "$GAME_RE"; sleep 15
      fi
    else
      if [ "$was_running" -eq 1 ]; then
        log "o jogo fechou (crash?)"
        crashes+=("$now")
        was_running=0
      fi
      recent=0
      for c in "${crashes[@]}"; do [ $((now - c)) -lt 3600 ] && recent=$((recent + 1)); done
      if [ "$recent" -ge 2 ] && [ "$(cat "$TR/speed.txt" 2>/dev/null)" != "2" ]; then
        log "$recent crashes na última hora: caindo para 2x"
        echo 2 > "$TR/speed.txt"
      fi
      if [ $((now - last_launch)) -gt 180 ]; then
        launch_game
        last_launch=$now
        log "modo automático: o plugin vai continuar o save e levar o Penitente até a arena"
      fi
    fi
    sleep 30 & wait $!
  done
}

case "${1:-}" in
  start)
    if [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; then echo "Já está rodando (pid $(cat "$PIDF"))."; exit 0; fi
    nohup setsid systemd-inhibit --what=sleep:idle:handle-lid-switch:handle-power-key --who=BlasBot \
      --why="Treino do BlasBot" --mode=block bash "$0" _run >> "$LOG" 2>&1 < /dev/null &
    sleep 2
    echo "Treino noturno iniciado (pid $(cat "$PIDF" 2>/dev/null)). Log: python/training/trainer.log"
    ;;
  _run) run ;;
  stop)
    pid=$(cat "$PIDF" 2>/dev/null)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then kill -TERM "$pid"; echo "Parando (pid $pid)..."; else echo "Não está rodando."; fi
    rm -f "$PIDF"
    ;;
  status)
    pid=$(cat "$PIDF" 2>/dev/null)
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then echo "RODANDO (pid $pid)"; else echo "parado"; fi
    game_running && echo "jogo: aberto" || echo "jogo: fechado"
    hb=$(heartbeat); [ "$hb" -gt 0 ] && echo "último estado do jogo: há $(( $(date +%s) - hb )) s"
    echo "--- log"; tail -n 8 "$LOG" 2>/dev/null
    echo "--- relatório"; head -n 5 "$TR/relatorio.txt" 2>/dev/null
    ;;
  *) sed -n '2,20p' "$0" ;;
esac

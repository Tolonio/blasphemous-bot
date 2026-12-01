#!/usr/bin/env bash
# Atalhos dos scripts Python no Linux:
#   bash bot.sh test      -> testa se o bot mexe o Penitente
#   bash bot.sh gravar    -> grava a luta (invencivel)
#   bash bot.sh analisar  -> monta o catalogo de ataques
#   bash bot.sh lutar     -> bot luta (aceita --god, --speed 2)
cd "$(dirname "$0")/python"
cmd="$1"; shift || true
case "$cmd" in
  test)     python3 test_input.py "$@" ;;
  gravar)   python3 record.py --god "$@" ;;
  analisar) python3 analyze.py "$@" ;;
  lutar)    python3 rules_bot.py "$@" ;;
  *) sed -n '2,6p' "$0" ;;
esac

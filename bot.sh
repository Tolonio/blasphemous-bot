#!/usr/bin/env bash
# Atalhos dos scripts Python no Linux:
#   bash bot.sh test      -> testa se o bot mexe o Penitente
#   bash bot.sh gravar    -> grava a luta (invencivel)
#   bash bot.sh analisar  -> monta o catalogo de ataques
#   bash bot.sh lutar     -> bot de regras antigo (aceita --god, --speed 2)
#   bash bot.sh treinar   -> treino autonomo sem parar (aceita --speed 5, --reset)
#   bash bot.sh relatorio -> mostra o relatorio do treino
#   bash bot.sh fsm       -> bot por maquina de estados (aceita --treino --lutas 10 --speed 3)
#   bash bot.sh resumo    -> resumo do fsm (dano por estado / por ataque)
#   bash bot.sh ctl ...   -> comandos curtos: estado | observar 5 | acao jump | curar | live
cd "$(dirname "$0")/python"
cmd="$1"; shift || true
case "$cmd" in
  test)     python3 test_input.py "$@" ;;
  gravar)   python3 record.py --god "$@" ;;
  analisar) python3 analyze.py "$@" ;;
  lutar)    python3 rules_bot.py "$@" ;;
  treinar)  python3 trainer.py "$@" ;;
  relatorio) cat training/relatorio.txt 2>/dev/null || echo "Ainda nao ha relatorio. Rode: bash bot.sh treinar" ;;
  fsm)      python3 fsm_bot.py "$@" ;;
  resumo)   cat training/fsm_resumo.txt 2>/dev/null || echo "Ainda nao ha resumo. Rode: bash bot.sh fsm --treino" ;;
  ctl)      python3 ctl.py "$@" ;;
  *) sed -n '2,11p' "$0" ;;
esac

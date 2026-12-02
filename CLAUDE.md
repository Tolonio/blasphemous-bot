# BlasBot — instruções para o Claude Code

Bot que luta contra a Crescencia (Blasphemous 2). O jogo roda no Linux via Proton com o plugin
`BlasBot.dll`, que expõe o estado e aceita comandos em TCP 127.0.0.1:7777 (um cliente por vez).
Responda em português.

## Arquitetura de controle
- **Malha interna — `python/fsm_bot.py`**: máquina de estados (APROXIMAR, NEUTRO, GUARDA, ESQUIVAR,
  ATACAR, PUNIR, CURAR) + controlador PD de distância. Parâmetros em `python/fsm_params.json`.
- **Malha externa — `python/trainer.py`**: aprende (bandit UCB) por GOLPE da chefe (família de
  animações, `python/families.py`): a reação e o tempo desde a anticipation (defesa) e quantas vezes
  bater na recovery/idle (punição, custo = levou − k·causou). Grava em `python/attacks.json` (v2).
- **Parkour — `python/parkour.py`**: fogo no chão (attackHit ~4x1,35 rente ao chão) -> gancho do
  chicote: R2 no controle = ação `Engagement`, com cima + direção da chefe; encadeia na queda.
  Argolas mágicas (`state["rings"]`) se existirem. Prioridade máxima no trainer e na FSM.
- **Demonstração**: F8 com o trainer rodando grava em `training/demo.jsonl`; o log do MelonLoader
  mostra "Você apertou: <ação>" para mapear botões do controle.
- A chefe só é curada quando chega a 250 de vida (fim da luta); vida virtual do Penitente zerada não
  cura a chefe. Ela nunca pode chegar a 0 (morreria no save): plugin tem `boss_floor`.

## Como operar pelo terminal
Sempre a partir da raiz do repositório:

| Comando | Uso |
|---|---|
| `bash bot.sh ctl estado` | foto do jogo em JSON (conecta e desconecta) |
| `bash bot.sh ctl observar 5` | 5 s de linhas compactas |
| `bash bot.sh ctl acao jump` | testa uma ação (`dash_away`, `dash_through`, `attack`, `left`, `right`, `flask`) |
| `bash bot.sh ctl live` | estado da FSM em execução (só lê arquivo, seguro) |
| `bash bot.sh fsm --treino --lutas 10 --speed 3` | avalia a FSM: 10 lutas invencível com vida virtual |
| `bash bot.sh resumo` | vitórias, dano por estado e por ataque |
| `bash bot.sh treinar --speed 3` | malha externa (roda sem fim; Ctrl+C) |
| `bash bot.sh relatorio` | relatório do trainer |
| `bash treino_noturno.sh start/status/stop` | treino a noite toda (inibe suspensão, relança o jogo) |
| `python3 python/tests/fake_game.py --port 7790 --rate 3` | jogo falso para testar sem o Blasphemous |

Regras:
- **Só um cliente por vez.** Conectar derruba o outro. Com `fsm`/`treinar` rodando, use só
  `ctl live` e os arquivos em `python/training/`. O `ctl` recusa se detectar outro script.
- Rode `fsm` e `treinar` **em segundo plano** (são longos) e leia os resultados quando terminarem.
- Se der "Não conectei no jogo", o jogo não está aberto/na arena: peça ao usuário, não insista.
- Plugin desatualizado (sem campo `dmg`): `bash build.sh` com o jogo fechado.

## Ciclo de ajuste (o que fazer quando pedirem para melhorar o bot)
1. `bash bot.sh fsm --treino --lutas 10 --speed 3` (fundo) → `bash bot.sh resumo`.
2. Leia onde o dano acontece:
   - muito dano em **ATACAR/PUNIR** → aumente `attack_cooldown`, reduza `punish_hits`/`attack_range`;
   - em **NEUTRO/APROXIMAR** → aumente `target_dist`, reveja `kp`/`kd` (oscilação = `kd` maior);
   - em **GUARDA/ESQUIVAR** ou concentrado num ataque → o `attacks.json` está errado para esse clip:
     rode o trainer mais tempo ou ajuste `reaction`/`delay` desse clip à mão.
3. Mude **um parâmetro por vez** em `fsm_params.json`, rode de novo e compare taxa de vitória e
   dano/luta (`python/training/fsm_lutas.csv`). Registre o que testou.
4. Não apague `python/training/` nem `learn.json` sem o usuário pedir.

## Build / setup
`bash build.sh` (compila o plugin, jogo fechado), `bash setup_linux.sh` (instalação).
Nunca suba `backup-save/` para o git.

## Testar sem o jogo
`python3 tests/fake_game.py --port 7790 --rate 3 &` e `python3 trainer.py --port 7790 --out /tmp/x
--attacks /tmp/x.json`. Use `--rate` 3 (não 20): a latência do Python distorce os tempos em acelerações altas.
Nunca aperte Ctrl com o jogo aberto (derruba o jogo no Proton).

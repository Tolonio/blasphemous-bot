# BlasBot — bot para a Crescencia (Blasphemous 2)

## Como funciona
```
 Blasphemous 2  <──  plugin BlasBot.dll (MelonLoader)  ──TCP 127.0.0.1:7777──>  Python (python/)
                     • lê Penitente, chefe, hitboxes          • grava lutas
                     • injeta botões (patch no InputManager)  • analisa ataques
                     • controla a velocidade (timeScale)      • decide as ações
```

## 0. Instalar num PC novo (do zero)
1. Instale o Blasphemous 2 pela Steam.
2. Clone este repositório e dê dois cliques em **`setup.bat`**: ele acha o jogo, instala
   MelonLoader + ModdingAPI + UIFramework + DebugMod (de `tools/`), .NET SDK 8 e Python (via winget)
   e compila o plugin.
3. Se ele pedir, abra o jogo **uma vez** (para o MelonLoader gerar as bibliotecas), feche e rode `build.bat`.
4. Seu save vem pela Steam Cloud. (`restaurar_save.bat` só funciona com um backup local em `backup-save/`, que não vai para o GitHub.)

## 0b. Linux / Ubuntu (jogo pelo Proton)
```bash
sudo apt install -y dotnet-sdk-8.0 python3 unzip
sudo apt install -y flatpak && flatpak install -y flathub com.github.Matoking.protontricks
git clone https://github.com/Tolonio/blasphemous-bot && cd blasphemous-bot
bash setup_linux.sh        # rode de novo depois de cada passo que ele pedir
```
- Na Steam: Blasphemous 2 > Propriedades > Geral > Opções de inicialização:
  `WINEDLLOVERRIDES="version=n,b" %command%`
- O setup instala o .NET Desktop Runtime 6 dentro do Proton (clique **Install** nas 2 janelas).
- Depois: `bash build.sh` (compilar) e `bash bot.sh test | gravar | analisar | lutar | treinar | relatorio`.
- Save: vem pela Steam Cloud (`restaurar_save_linux.sh` usa um backup local em `backup-save/`, fora do GitHub).

## 1. Compilar o plugin
Feche o jogo e dê dois cliques em `build.bat`. Ele compila e já copia
`BlasBot.dll` para `Blasphemous 2\Modding\plugins`.

## 2. Atalhos dentro do jogo
| Tecla | Função |
|---|---|
| F7  | liga/desliga a volta automática à arena depois de morrer |
| F8  | liga/desliga o controle do bot |
| F9  | velocidade 1x → 2x → 3x → 5x → 1x |
| F10 | modo invencível (vida sempre cheia) |
| F1/F2 | DebugMod: informações / hitboxes |

## 3. Scripts (rode dentro da pasta `python`)
| Script | Para quê |
|---|---|
| `python test_input.py` | teste: o bot anda, pula, ataca e dá dash? (fique num lugar seguro) |
| `python record.py --god` | grava a luta e mostra cada ataque da Crescencia |
| `python analyze.py` | monta o catálogo de ataques e o `attacks.json` |
| `python rules_bot.py` | o bot luta usando `attacks.json` (`--god`, `--speed 2`) |
| `python trainer.py` | **treino autônomo**: luta sem parar, aprende defesa e punição por golpe (`--speed 2`, `--k 0.5`, `--reset`) |

### Treino autônomo (`bash bot.sh treinar`)
1. Leve o Penitente até a arena da Crescencia e comece a luta.
2. Rode `bash bot.sh treinar` e deixe rodando (padrão: jogo a 3x).
- O Penitente fica invencível, mas o treinador conta o dano numa **vida virtual**:
  zerou = derrota; chefe abaixo de 15% = vitória. Em ambos ele cura a chefe e começa outra luta.
- **Aprende por golpe**, não por animação: `BS201_ATK01_boss_anticipation → attack → recovery`
  (e as variantes `Mirror`) são uma ocorrência do golpe `BS201_ATK01` (veja `python/families.py`).
  Os tempos contam desde a anticipation, que é o aviso, então ele reage antes do golpe.
- **Defesa** (UCB por golpe): observa quando o golpe acerta e testa `jump` / `dash_away` /
  `dash_through` de 0,1 a 0,6 s antes. Custo = dano levado antes da recovery.
- **Punição** (UCB por golpe): na recovery de cada golpe e no idle, anda até a chefe e bate
  0, 1, 2 ou 3 vezes. Custo = dano levado − k × dano causado (`--k`, padrão 0,5).
- **Parkour do fogo** (`python/parkour.py`): quando o chão pega fogo (hitboxes largas rente ao
  chão), o bot usa o **gancho do chicote** (R2 no controle = ação `Engagement` do jogo), segurando
  cima + direção da chefe, e encadeia um gancho a cada queda, como na demonstração gravada.
  Se houver argolas mágicas, pendura nelas. Cada fogo vai para `python/training/parkour.jsonl`.
- **Demonstração**: com o trainer rodando, aperte F8 (o jogo volta a 1x) e jogue; tudo vai para
  `python/training/demo.jsonl`, e o log do MelonLoader mostra "Você apertou: ..." com o nome da
  ação de cada botão. F8 de novo devolve o controle ao bot.
- Tudo é salvo em `python/training/` e continua de onde parou. O melhor vai para `attacks.json`.
- `bash bot.sh relatorio` mostra o resumo: no topo, o **dano médio na chefe por luta** nas últimas 20.
  O aprendizado antigo (por animação) ficou em `python/training_v1/`.

### Treino a noite toda (`bash treino_noturno.sh start`)
```bash
bash treino_noturno.sh start    # segundo plano; pode fechar o terminal
bash treino_noturno.sh status   # rodando? último estado, log e topo do relatório
bash treino_noturno.sh stop
```
- Bloqueia a suspensão (inclusive ao fechar a tampa) e ignora um toque no botão de ligar
  (segurar ~4 s ainda desliga) com `systemd-inhibit` só enquanto roda;
  nenhuma configuração do sistema é alterada. Log em `python/training/trainer.log`.
- Se o jogo fechar, relança pela Steam; se travar (10 min sem estado), fecha e relança;
  com 2 crashes em 1 hora cai de 3x para 2x (`python/training/speed.txt`).
- **Depois de relançar, o jogo para no menu**: alguém precisa carregar o save e levar o Penitente
  até a Crescencia de novo. O bot só espera.
- Não aperte Ctrl com o jogo aberto (no Proton isso derruba o jogo).

### Bot por máquina de estados (`bash bot.sh fsm`)
Controlador em duas malhas: a **FSM** (`fsm_bot.py`) decide frame a frame
(aproximar / neutro / guarda / esquivar / atacar / punir / curar, com controle PD da distância),
e o **trainer** aprende as reações de cada ataque em `attacks.json`, que a FSM usa.
- `bash bot.sh fsm --treino --lutas 10 --speed 3` mede a FSM (invencível + vida virtual).
- `bash bot.sh resumo` mostra vitórias e **onde** o bot leva dano (por estado e por ataque).
- Ajuste fino em `python/fsm_params.json`.

### Usar com o Claude Code no terminal
Instale e abra o Claude Code na pasta do repositório (ele lê o `CLAUDE.md`):
```bash
curl -fsSL https://claude.ai/install.sh | bash
cd blasphemous-bot && claude
```
Com o jogo aberto na arena, peça por exemplo: *"rode 10 lutas da FSM e ajuste os parâmetros"*.
Ele usa `bash bot.sh ctl estado | observar | acao | live` para ver e testar o jogo.

## 4. attacks.json (v2, gerado pelo trainer)
Por golpe (família): `reaction` = `ignore | jump | dash_away | dash_through`, `delay` (segundos
desde o início do golpe, isto é, da anticipation), `punish` (golpes na recovery/idle) e faixa de distância.

## Backup
`backup-save/` é só local (está no `.gitignore`): nunca suba seu save para o GitHub.

## Licença
Código deste repositório: MIT (veja `LICENSE`).
Os arquivos em `tools/` são de terceiros e seguem as licenças dos projetos originais:
[MelonLoader](https://github.com/LavaGang/MelonLoader),
[BlasII.ModdingTools](https://github.com/BrandenEK/BlasII.ModdingTools),
[ModdingAPI](https://github.com/BrandenEK/BlasII.ModdingAPI),
[DebugMod](https://github.com/BrandenEK/BlasII.DebugMod),
[UIFramework](https://github.com/BrandenEK/BlasII.Framework.UI).
Blasphemous 2 é da The Game Kitchen / Team17; nenhum arquivo do jogo está neste repositório.


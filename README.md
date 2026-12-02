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
- Depois: `bash build.sh` (compilar) e `bash bot.sh test | gravar | analisar | lutar`.
- Save: vem pela Steam Cloud (`restaurar_save_linux.sh` usa um backup local em `backup-save/`, fora do GitHub).

## 1. Compilar o plugin
Feche o jogo e dê dois cliques em `build.bat`. Ele compila e já copia
`BlasBot.dll` para `Blasphemous 2\Modding\plugins`.

## 2. Atalhos dentro do jogo
| Tecla | Função |
|---|---|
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

## 4. attacks.json
Para cada animação da chefe: `reaction` = `ignore | jump | dash_away | dash_through | parry | punish`,
`delay` (segundos após o início da animação) e faixa de distância.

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


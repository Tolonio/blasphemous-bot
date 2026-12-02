#!/usr/bin/env bash
# Instalacao do BlasBot no Linux (Ubuntu). O jogo roda pelo Proton.
# Uso:  bash setup_linux.sh
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
step(){ echo -e "\n\033[36m==> $*\033[0m"; }
ok(){ echo -e "    \033[32mOK:\033[0m $*"; }
warn(){ echo -e "    \033[33mATENCAO:\033[0m $*"; }

# ------------------------------------------------------------ 1. pasta do jogo
step "Procurando o Blasphemous 2"
# Uso alternativo: bash setup_linux.sh "/caminho/para/Blasphemous 2"
STEAMS=("$HOME/.local/share/Steam" "$HOME/.steam/steam" "$HOME/.steam/root" "$HOME/snap/steam/common/.local/share/Steam" "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam" "$HOME/.var/app/com.valvesoftware.Steam/data/Steam")
CANDS=()
[ -n "$1" ] && CANDS+=("$1")
for s in "${STEAMS[@]}"; do CANDS+=("$s/steamapps/common/Blasphemous 2"); done
for s in "${STEAMS[@]}"; do vdf="$s/steamapps/libraryfolders.vdf"
  [ -f "$vdf" ] && while read -r p; do CANDS+=("$p/steamapps/common/Blasphemous 2"); done < <(grep -oP '"path"\s+"\K[^"]+' "$vdf")
done
GAME=""
for c in "${CANDS[@]}"; do [ -f "$c/Blasphemous 2.exe" ] && GAME="$c" && break; done
if [ -z "$GAME" ]; then
  echo "Nao achei o Blasphemous 2 nos lugares padrao. Procurando no disco (pode levar um pouco)..."
  F="$(find "$HOME" /mnt /media -name 'Blasphemous 2.exe' -not -path '*/blasphemous-bot/*' 2>/dev/null | head -1)"
  [ -n "$F" ] && GAME="$(dirname "$F")"
fi
if [ -z "$GAME" ]; then
  echo "Nao achei o Blasphemous 2. Ele esta instalado pela Steam neste notebook?"
  echo "Se estiver em outro lugar, rode:  bash setup_linux.sh \"/caminho/da/pasta/Blasphemous 2\""
  exit 1
fi
ok "$GAME"
STEAMAPPS="$(dirname "$(dirname "$GAME")")"
cat > "$ROOT/plugin/Directory.Build.props" <<PROPS
<Project><PropertyGroup><GameDir>$GAME</GameDir></PropertyGroup></Project>
PROPS

# ------------------------------------------------------------ 2. mods
step "Ferramentas de modding (MelonLoader) e mods"
command -v unzip >/dev/null || { echo "Instale o unzip:  sudo apt install unzip"; exit 1; }
unzip -o -q "$ROOT/tools/modding-tools-win64.zip" -d "$GAME"; ok "MelonLoader + Modding"
for z in "$ROOT"/tools/mods/*.zip; do unzip -o -q "$z" -d "$GAME/Modding"; ok "$(basename "$z")"; done

# ------------------------------------------------------------ 3. .NET Desktop Runtime 6 dentro do Proton
step ".NET Desktop Runtime 6 no prefixo do Proton (necessario para o MelonLoader)"
PFX="$STEAMAPPS/compatdata/2114740/pfx"
if [ ! -d "$PFX" ]; then
  warn "O jogo ainda nao foi aberto nenhuma vez neste PC. Abra pela Steam uma vez (sem mods), feche e rode este script de novo."
  exit 0
fi
if ls "$PFX/drive_c/Program Files/dotnet/shared/Microsoft.WindowsDesktop.App/" 2>/dev/null | grep -q '^6\.'; then
  ok "ja instalado"
else
  PT=""
  if command -v protontricks >/dev/null; then PT="protontricks"
  elif flatpak info com.github.Matoking.protontricks >/dev/null 2>&1; then PT="flatpak run com.github.Matoking.protontricks"
  fi
  if [ -z "$PT" ]; then
    echo "Instale o protontricks e rode de novo:"
    echo "    sudo apt install flatpak && flatpak install -y flathub com.github.Matoking.protontricks"
    echo "    (ou: sudo apt install protontricks)"
    exit 1
  fi
  echo "    Vao abrir 2 janelas de instalacao: clique em 'Install' nas duas (x86 e x64)."
  $PT 2114740 dotnetdesktop6
  ok "dotnetdesktop6"
fi

# ------------------------------------------------------------ 4. opcao de inicializacao da Steam
step "Opcao de inicializacao na Steam (passo manual)"
echo "    Steam > Biblioteca > Blasphemous 2 > Propriedades > Geral > Opcoes de inicializacao:"
echo '        WINEDLLOVERRIDES="version=n,b" %command%'

# ------------------------------------------------------------ 5. .NET SDK 8 e Python (lado Linux)
step ".NET SDK 8"
if command -v dotnet >/dev/null && dotnet --list-sdks | grep -q '^8\.'; then ok "$(dotnet --version)"
else echo "    Instale com:  sudo apt install -y dotnet-sdk-8.0   e rode este script de novo."; exit 1; fi
step "Python"
command -v python3 >/dev/null && ok "$(python3 --version)" || { echo "    sudo apt install -y python3"; exit 1; }

# ------------------------------------------------------------ 6. compilar
step "Compilando o plugin"
if [ ! -f "$GAME/MelonLoader/Il2CppAssemblies/Il2CppTGK.Game.dll" ]; then
  warn "Abra o jogo UMA vez com a opcao de inicializacao acima e espere o menu (a 1a vez demora). Feche e rode:  bash build.sh"
  exit 0
fi
(cd "$ROOT/plugin" && dotnet build -c Release)
ok "BlasBot.dll em $GAME/Modding/plugins"
echo -e "\n\033[32mPronto! Abra o jogo e rode:  bash bot.sh test\033[0m"

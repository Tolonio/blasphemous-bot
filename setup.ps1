# Instalacao completa do BlasBot num PC novo (Windows).
# Rode pelo setup.bat (dois cliques). Pode rodar de novo quantas vezes quiser.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
function Step($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "    OK: $m" -ForegroundColor Green }
function Warn($m) { Write-Host "    ATENCAO: $m" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 1. pasta do jogo
Step "Procurando o Blasphemous 2"
$candidates = @("C:\Program Files (x86)\Steam\steamapps\common\Blasphemous 2")
try {
    $steam = (Get-ItemProperty "HKCU:\Software\Valve\Steam" -ErrorAction Stop).SteamPath -replace "/", "\"
    $vdf = Join-Path $steam "steamapps\libraryfolders.vdf"
    if (Test-Path $vdf) {
        foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([^"]+)"')) {
            $candidates += (Join-Path ($m.Groups[1].Value -replace "\\\\", "\") "steamapps\common\Blasphemous 2")
        }
    }
} catch { }
$GameDir = $candidates | Where-Object { Test-Path (Join-Path $_ "Blasphemous 2.exe") } | Select-Object -First 1
if (-not $GameDir) {
    Write-Host "Nao achei o Blasphemous 2 instalado. Instale pela Steam e rode o setup de novo." -ForegroundColor Red
    exit 1
}
Ok $GameDir

# Grava a pasta do jogo para o build usar
@"
<Project>
  <PropertyGroup>
    <GameDir>$GameDir</GameDir>
  </PropertyGroup>
</Project>
"@ | Set-Content -Encoding UTF8 (Join-Path $Root "plugin\Directory.Build.props")

# ---------------------------------------------------------------- 2. ferramentas de modding
Step "Instalando as ferramentas de modding (MelonLoader)"
if (Get-Process -Name "Blasphemous 2" -ErrorAction SilentlyContinue) {
    Write-Host "Feche o Blasphemous 2 e rode o setup de novo." -ForegroundColor Red
    exit 1
}
Expand-Archive -Force (Join-Path $Root "tools\modding-tools-win64.zip") $GameDir
Ok "MelonLoader + pasta Modding"

Step "Instalando os mods (ModdingAPI, UIFramework, DebugMod)"
$modding = Join-Path $GameDir "Modding"
Get-ChildItem (Join-Path $Root "tools\mods\*.zip") | ForEach-Object {
    Expand-Archive -Force $_.FullName $modding
    Ok $_.Name
}

# ---------------------------------------------------------------- 3. .NET e Python
function Have($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

Step ".NET SDK 8"
$hasSdk8 = (Have dotnet) -and ((dotnet --list-sdks 2>$null) -match "^8\.")
if (-not $hasSdk8) {
    winget install --id Microsoft.DotNet.SDK.8 -e --accept-package-agreements --accept-source-agreements
    Refresh-Path
}
if ((Have dotnet) -and ((dotnet --list-sdks 2>$null) -match "^8\.")) { Ok (dotnet --version) } else { Warn ".NET SDK 8 nao encontrado; instale manualmente: winget install Microsoft.DotNet.SDK.8" }

Step "Python"
if (-not (Have python) -or ((python --version 2>&1) -notmatch "Python 3")) {
    winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
    Refresh-Path
}
if (Have python) { Ok (python --version 2>&1) } else { Warn "Python nao encontrado; feche e abra o terminal ou instale: winget install Python.Python.3.12" }

# ---------------------------------------------------------------- 4. compilar (se o jogo ja gerou as bibliotecas)
Step "Compilando o plugin BlasBot"
$il2cpp = Join-Path $GameDir "MelonLoader\Il2CppAssemblies\Il2CppTGK.Game.dll"
if (-not (Test-Path $il2cpp)) {
    Warn "Falta abrir o jogo UMA vez para o MelonLoader gerar as bibliotecas."
    Write-Host "    1) Abra o Blasphemous 2 pela Steam e espere chegar no menu (a 1a vez demora)."
    Write-Host "    2) Feche o jogo."
    Write-Host "    3) Rode build.bat."
    exit 0
}
Push-Location (Join-Path $Root "plugin")
dotnet build -c Release
$code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Write-Host "Erro na compilacao (veja acima)." -ForegroundColor Red; exit 1 }
Ok "BlasBot.dll instalado em $modding\plugins"

Write-Host "`nTudo pronto! Abra o jogo pela Steam e rode 1_testar_input.bat" -ForegroundColor Green

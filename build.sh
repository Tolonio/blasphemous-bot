#!/usr/bin/env bash
# Compila o plugin e copia para Modding/plugins (feche o jogo antes)
cd "$(dirname "$0")/plugin" && dotnet build -c Release

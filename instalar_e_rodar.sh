#!/usr/bin/env bash
# Instala tudo e sobe o Procurador de Imóveis (Linux/Mac).
# Uso: abra um terminal nesta pasta e rode  ./instalar_e_rodar.sh
#      (ou  bash instalar_e_rodar.sh  se o arquivo perdeu a permissão de execução)
set -e
cd "$(dirname "$0")"

python_ok() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

achar_python() {
  PY=""
  for candidato in python3 python python3.14 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidato" >/dev/null 2>&1 && python_ok "$candidato"; then
      PY="$candidato"
      return
    fi
  done
}

instalar_python() {
  echo "Não encontrei o Python 3.10 ou mais novo — vou tentar instalar (pode pedir sua senha)."
  if [ "$(uname -s)" = "Darwin" ]; then
    if command -v brew >/dev/null 2>&1; then
      brew install python
    else
      echo "No Mac, instale o Python por https://www.python.org/downloads/ e rode este script de novo."
      exit 1
    fi
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y python3 python3-venv python3-pip
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y python3 python3-pip
  elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm python python-pip
  elif command -v zypper >/dev/null 2>&1; then
    sudo zypper install -y python3 python3-pip
  else
    echo "Não reconheci o gerenciador de pacotes da sua distro."
    echo "Instale o Python 3.10+ manualmente e rode este script de novo."
    exit 1
  fi
}

echo "Procurando o Python (3.10 ou mais novo) neste computador..."
achar_python
if [ -z "$PY" ]; then
  instalar_python
  achar_python
  if [ -z "$PY" ]; then
    echo "Ainda não achei um Python 3.10+ depois de instalar. Instale manualmente e rode de novo."
    exit 1
  fi
fi
echo "Usando $PY ($("$PY" --version 2>&1))"

if [ ! -x .venv/bin/python ]; then
  echo "Criando o ambiente Python isolado deste programa (.venv)..."
  rm -rf .venv
  if ! "$PY" -m venv .venv; then
    # Ubuntu/Debian vêm sem o módulo venv por padrão
    if command -v apt-get >/dev/null 2>&1; then
      echo "Faltou o pacote python3-venv — instalando (pode pedir sua senha)..."
      rm -rf .venv
      sudo apt-get install -y python3-venv
      "$PY" -m venv .venv
    else
      echo "Não consegui criar o ambiente Python (.venv)."
      exit 1
    fi
  fi
fi

echo
echo "Instalando o que falta e subindo o programa..."
echo
exec ./.venv/bin/python -m procurador.instalacao

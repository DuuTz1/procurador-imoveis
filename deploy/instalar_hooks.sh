#!/usr/bin/env bash
# Liga a checagem de segredos/dados antes de cada commit (uma vez por clone).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
chmod +x deploy/hooks/*
git config core.hooksPath deploy/hooks
echo "Pronto: a checagem roda em todo 'git commit'. Para conferir tudo agora: python3 deploy/hooks/pre-commit --tudo"

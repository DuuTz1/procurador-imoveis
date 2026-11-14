#!/usr/bin/env bash
# Instala os serviços e timers do systemd (modo usuário, sem root) apontando pra esta pasta.
# Uso:  bash deploy/instalar_systemd.sh            (instala e liga tudo)
#       bash deploy/instalar_systemd.sh --sem-ligar (só grava os arquivos)
# Antes: criar o ambiente (python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
#        && .venv/bin/playwright install chromium).
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESTINO="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
[ -x "$DIR/.venv/bin/python" ] || { echo "Falta o ambiente: $DIR/.venv (veja o topo deste script)"; exit 1; }
command -v systemctl >/dev/null || { echo "systemctl não encontrado: sem systemd, use ./instalar_e_rodar.sh"; exit 1; }
mkdir -p "$DESTINO"
for modelo in "$DIR"/deploy/systemd/*.in; do
  nome="$(basename "${modelo%.in}")"
  sed "s#__DIR__#$DIR#g" "$modelo" > "$DESTINO/$nome"
  echo "gravado: $DESTINO/$nome"
done
systemctl --user daemon-reload
if [ "${1:-}" != "--sem-ligar" ]; then
  systemctl --user enable --now procurador-imoveis-web.service
  for t in scan venda-scan venda-completar olx-completar; do systemctl --user enable --now "procurador-imoveis-$t.timer"; done
  echo "Pronto. Página: http://localhost:8001/anuncios.html (o intervalo das buscas se muda em Configuração)."
fi

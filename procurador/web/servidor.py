"""Servidor HTTP local: serve os arquivos estáticos (anuncios.html,
configuracao.html) e uma API mínima pra ler/salvar config.json e disparar
uma busca manual."""
import http.server
import json
import os
import subprocess
import sys

from procurador.nucleo import agenda
from procurador.nucleo import caminhos
from procurador.nucleo import config as config_mod

RAIZ = str(caminhos.RAIZ)                 # onde está o código (e o .venv)
DADOS = caminhos.pasta_dados()            # onde o sistema grava tudo o que gera (fora do git)
ESTATICOS = str(caminhos.ESTATICOS)       # páginas fixas: configuração, importação do DF Imóveis
# Da pasta de dados só estas páginas geradas são servidas: o resto (CSVs, notificacoes.json com o
# token do bot, logs) nunca sai pela rede (antes o servidor expunha a pasta inteira do projeto).
PAGINAS_GERADAS = ("anuncios.html", "anuncios_venda.html")
# As buscas precisam do Python do ambiente virtual (Playwright etc.). O serviço web roda
# com o Python do sistema, então sys.executable não serve pra disparar procurador/jobs/aluguel.py daqui —
# o botão "rodar busca" morria em silêncio com ModuleNotFoundError.
_VENV = os.path.join(RAIZ, ".venv", "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")
PYTHON = _VENV if os.path.exists(_VENV) else sys.executable
PORTA = 8001


TAMANHO_MAX_PAGINA = 8 * 1024 * 1024


def _receber_pagina_dfimoveis(dados) -> tuple[dict, int]:
    """Guarda o HTML em importar_dfimoveis/ e dispara o importador (que espera a trava
    dos arquivos). Devolve um resumo do que tinha na página pra pessoa ver na hora."""
    import re
    import time
    html = (dados or {}).get("html") or ""
    url = (dados or {}).get("url") or ""
    if not html or len(html) > TAMANHO_MAX_PAGINA or "dfimoveis.com.br" not in url:
        return {"ok": False, "mensagem": "Isso não parece uma página do DF Imóveis."}, 400
    from procurador.portais import dfimoveis_scraper as df
    cards = df._parse_pagina(html)
    e_anuncio = 'id="descricaoDoImovel"' in html
    if not cards and not e_anuncio:
        return {"ok": False, "mensagem": "Não achei anúncios nesta página. Abra uma página de busca "
                                         "(lista de casas) ou a página de um anúncio e clique de novo."}, 200
    if e_anuncio and 'rel="canonical"' not in html:
        html = html.replace("<head>", f'<head><link rel="canonical" href="{url.split("?")[0]}">', 1)
    pasta = caminhos.pasta("importar_dfimoveis")
    os.makedirs(pasta, exist_ok=True)
    nome = f"navegador_{time.strftime('%Y%m%d_%H%M%S')}_{abs(hash(url)) % 10000:04d}.html"
    with open(os.path.join(pasta, nome), "w", encoding="utf-8") as f:
        f.write(html)
    cfg = config_mod.carregar()
    dentro = [a for a in cards if a["preco_num"] and a["preco_num"] <= cfg["preco_max"]
              and a["quartos"] and int(a["quartos"]) >= cfg["quartos_min"]]
    subprocess.Popen([PYTHON, "-m", "procurador.jobs.importar_dfimoveis"], cwd=RAIZ,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proxima = re.search(r'href="([^"]*pagina=\d+[^"]*)"[^>]*>\s*(?:Pr[óo]xim|&raquo;|›|»)', html)
    partes = []
    if cards:
        partes.append(f"{len(cards)} anúncio(s) lidos nesta página, {len(dentro)} dentro dos seus critérios "
                      f"({cfg['quartos_min']}+ quartos, até R$ {cfg['preco_max']})")
    if e_anuncio:
        partes.append("página de anúncio recebida (descrição, fotos e condomínio)")
    return {"ok": True, "mensagem": "; ".join(partes) + ". Importando em segundo plano — aparece na página em instantes "
            "(ou após a busca em andamento terminar).", "tem_proxima": bool(proxima)}, 200


# --- busca manual ("Salvar e buscar agora"): acompanha o processo e resume o resultado ---
SCRIPTS = {"aluguel": ("procurador.jobs.aluguel", "anuncios.csv"), "venda": ("procurador.jobs.venda", "anuncios_venda.csv")}  # (módulo, csv)
BUSCAS: dict = {}  # modo -> {"proc": Popen, "inicio": datetime}


def _log_da_busca(modo: str) -> str:
    return os.path.join(DADOS, f"busca_manual_{modo}.log")


def _iniciar_busca(modo: str) -> dict:
    from datetime import datetime
    atual = BUSCAS.get(modo)
    if atual and atual["proc"].poll() is None:
        return {"iniciado": True, "ja_rodando": True}
    # -u: sem buffer, pra página de configuração mostrar o andamento em tempo real
    run_id = datetime.now().strftime("manual-%Y%m%d-%H%M%S")
    with open(_log_da_busca(modo), "w", encoding="utf-8") as log:
        proc = subprocess.Popen([PYTHON, "-u", "-m", SCRIPTS[modo][0]], cwd=RAIZ,
                                stdout=log, stderr=subprocess.STDOUT, env={**os.environ, "PROCURADOR_RUN_ID": run_id})
    BUSCAS[modo] = {"proc": proc, "inicio": datetime.now(), "run_id": run_id}
    return {"iniciado": True}


def _status_busca(modo: str) -> dict:
    """O que a página de configuração mostra: se está rodando, as últimas linhas do
    andamento, o resultado por site e os anúncios que entraram nesta busca."""
    import csv
    atual = BUSCAS.get(modo)
    if not atual:
        return {"estado": "nenhuma"}
    inicio = atual["inicio"]
    codigo = atual["proc"].poll()
    try:
        with open(_log_da_busca(modo), encoding="utf-8", errors="replace") as f:
            linhas = [l.rstrip() for l in f if l.strip()]
    except OSError:
        linhas = []
    if codigo is None:
        # o main espera calado enquanto outra busca (a agendada) segura a trava dos arquivos
        estado = "rodando" if linhas else "aguardando"
    else:
        estado = "terminou" if codigo == 0 else "erro"
    sites = []
    try:
        with open(os.path.join(DADOS, "execucoes.jsonl"), encoding="utf-8") as f:
            for l in f.readlines()[-300:]:
                try:
                    e = json.loads(l)
                except json.JSONDecodeError:
                    continue
                if e.get("run_id") == atual["run_id"]:
                    sites.append({k: e.get(k) for k in ("site", "estado", "encontrados", "novos", "removidos_agora",
                                                        "restaurados", "erro")})
    except OSError:
        pass
    novos = []
    try:
        desde = inicio.strftime("%Y-%m-%d %H:%M")
        with open(os.path.join(DADOS, SCRIPTS[modo][1]), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("encontrado_em") or "") >= desde:
                    novos.append({k: r.get(k, "") for k in ("site", "titulo", "preco", "cidade", "quartos", "link", "excluido")})
    except OSError:
        pass
    return {"estado": estado, "inicio": inicio.strftime("%d/%m %H:%M"),
            "segundos": int((__import__("datetime").datetime.now() - inicio).total_seconds()),
            "log": linhas[-12:], "sites": sites, "novos": novos}


def _salvar_config(modo: str, dados: dict) -> dict:
    """Salva e, se o intervalo mudou, reprograma o timer da busca automática."""
    carregar, salvar = ((config_mod.carregar, config_mod.salvar) if modo == "aluguel"
                        else (config_mod.carregar_venda, config_mod.salvar_venda))
    antes = carregar().get("intervalo_min")
    novo = salvar(dados)
    extra = {}
    if "intervalo_min" in dados and novo["intervalo_min"] != antes:
        extra["agenda"] = agenda.aplicar(modo, novo["intervalo_min"])
    return {**novo, **extra, "proxima_busca": agenda.proxima(modo)}


# Só estes arquivos são entregues. Antes o servidor entregava a pasta inteira (e escuta em 0.0.0.0):
# qualquer pessoa na rede lia /notificacoes.json (token do Telegram), os CSVs, o código e o .git.
PAGINAS_PUBLICAS = {
    "/anuncios.html", "/anuncios_venda.html", "/configuracao.html", "/configuracao_venda.html",
    "/dfimoveis_receber.html", "/status_busca.js",
}


def _caminho_publico(caminho: str) -> bool:
    import urllib.parse
    return urllib.parse.unquote(caminho.split("?", 1)[0].split("#", 1)[0]) in PAGINAS_PUBLICAS


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ESTATICOS, **kwargs)

    def translate_path(self, path):
        """Páginas fixas vêm de web/estaticos/; as geradas (anuncios*.html), de dados/."""
        nome = path.split("?", 1)[0].split("#", 1)[0].lstrip("/")
        if nome in PAGINAS_GERADAS:
            return os.path.join(DADOS, nome)
        return super().translate_path(path)

    def list_directory(self, path):
        self.send_error(404, "No permission to list directory")  # nada de listar pastas
        return None

    def _negar(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        if not _caminho_publico(self.path):
            return self._negar()
        super().do_HEAD()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(302)
            self.send_header("Location", "/anuncios.html")
            self.end_headers()
            return
        if self.path == "/api/config":
            self._responder_json({**config_mod.carregar(), "proxima_busca": agenda.proxima("aluguel")})
            return
        if self.path == "/api/config-venda":
            self._responder_json({**config_mod.carregar_venda(), "proxima_busca": agenda.proxima("venda")})
            return
        if self.path.split("?")[0] == "/api/status-busca":
            self._responder_json(_status_busca("venda" if "modo=venda" in self.path else "aluguel"))
            return
        if self.path.split("?", 1)[0] == "/":
            self.send_response(302)
            self.send_header("Location", "/anuncios.html")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if not _caminho_publico(self.path):
            return self._negar()
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/config":
            dados = self._ler_corpo_json()
            if dados is None:
                return
            self._responder_json(_salvar_config("aluguel", dados))
            return

        if self.path == "/api/config-venda":
            dados = self._ler_corpo_json()
            if dados is None:
                return
            self._responder_json(_salvar_config("venda", dados))
            return

        if self.path == "/api/rodar-busca":
            # roda o procurador/jobs/aluguel.py direto (mesmo Python deste servidor) em vez de depender
            # do systemd — funciona igual em Windows/Mac/Linux. Não espera terminar,
            # a busca completa pode levar alguns minutos.
            try:
                self._responder_json(_iniciar_busca("aluguel"))
            except OSError as erro:
                self._responder_json({"iniciado": False, "erro": str(erro)}, status=500)
            return

        if self.path == "/api/rodar-busca-venda":
            try:
                self._responder_json(_iniciar_busca("venda"))
            except OSError as erro:
                self._responder_json({"iniciado": False, "erro": str(erro)}, status=500)
            return

        if self.path == "/api/importar-dfimoveis":
            # página do DF Imóveis que o usuário está vendo no navegador dele, enviada pelo
            # botão de favoritos (dfimoveis_receber.html). O site barra acesso automatizado;
            # aqui quem navega é a pessoa, o sistema só lê o que ela abriu.
            self._responder_json(*_receber_pagina_dfimoveis(self._ler_corpo_json()))
            return

        self.send_response(404)
        self.end_headers()

    def _ler_corpo_json(self):
        tamanho = int(self.headers.get("Content-Length", 0))
        corpo = self.rfile.read(tamanho) if tamanho else b"{}"
        try:
            return json.loads(corpo)
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return None

    def _responder_json(self, dados, status=200):
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, format, *args):
        pass  # o log padrão (uma linha por request de imagem) só faz barulho aqui


if __name__ == "__main__":
    servidor = http.server.ThreadingHTTPServer(("0.0.0.0", PORTA), Handler)
    print(f"Servindo em http://0.0.0.0:{PORTA}")
    servidor.serve_forever()

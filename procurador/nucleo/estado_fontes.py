"""Avisos sobre o funcionamento de um portal, para as páginas e para quem instala.

Hoje só o DF Imóveis precisa disso: o site barra navegação automática (não contornamos) e o
navegador dele precisa de tela. Em vez de a pessoa descobrir sozinha que "faltam anúncios",
a página mostra o estado real e o caminho que funciona (a importação manual).

Só lê arquivos de dados (bloqueio e histórico de execuções): não importa navegador nenhum,
então o gerador de páginas e o servidor continuam leves.
"""
import json
from datetime import datetime

from procurador.nucleo import caminhos, execucoes

SITE_DFIMOVEIS = "DF Imóveis"
_FORMATO = "%Y-%m-%d %H:%M"
# mesmo arquivo que procurador/portais/dfimoveis_scraper.py grava
ARQUIVO_BLOQUEIO = caminhos.arquivo("dfimoveis_bloqueio.json")
LINK_IMPORTACAO = "/dfimoveis_receber.html"

MOTIVOS = {
    "sem_tela": "este computador não tem tela e o Xvfb (tela virtual) não está instalado "
                "(no Debian/Ubuntu: sudo apt install xvfb)",
    "navegador": "o navegador do sistema não abriu (confira a instalação do Chromium do Playwright)",
}


def _data(texto: str) -> str:
    try:
        return datetime.strptime(texto, _FORMATO).strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return texto or "?"


def _bloqueio_ativo(agora: datetime) -> dict:
    try:
        with open(ARQUIVO_BLOQUEIO, encoding="utf-8") as f:
            b = json.load(f)
        if b.get("proxima") and agora < datetime.strptime(b["proxima"], _FORMATO):
            return b
    except (OSError, ValueError):
        pass
    return {}


def aviso_dfimoveis(agora: datetime | None = None) -> dict | None:
    """None quando está tudo bem. Senão {"texto": ..., "link": ..., "rotulo_link": ...}."""
    agora = agora or datetime.now()
    b = _bloqueio_ativo(agora)
    if b:
        return {"texto": (f"DF Imóveis com cobertura parcial: o site pediu a verificação anti-robô (desde {_data(b.get('desde'))}). "
                          f"O sistema não a contorna: espera até {_data(b.get('proxima'))} e tenta de novo. Anúncios dele podem "
                          "faltar e os que saíram do ar não são removidos. Para a lista completa, importe pelo seu navegador."),
                "link": LINK_IMPORTACAO, "rotulo_link": "Importar do DF Imóveis"}
    ultima = None
    for r in execucoes.carregar(execucoes.CAMINHO):  # CAMINHO lido na hora (testes o trocam)
        if r.get("site") == SITE_DFIMOVEIS:
            ultima = r
    if ultima and ultima.get("estado") in ("incompleta", "suspeita", "falha"):
        motivo = MOTIVOS.get(ultima.get("motivo"), "a última busca ficou incompleta (o site limita o acesso automático: "
                                                   "costuma entregar só a primeira página)")
        return {"texto": f"DF Imóveis com cobertura parcial: {motivo}. Anúncios dele podem faltar e os que saíram do ar "
                         "não são removidos. Para a lista completa, importe pelo seu navegador.",
                "link": LINK_IMPORTACAO, "rotulo_link": "Importar do DF Imóveis"}
    return None

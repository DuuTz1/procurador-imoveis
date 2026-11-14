"""Helper pra sites com bloqueio agressivo do Cloudflare, que corta a sessão
já na segunda visita (ZAP Imóveis, WImóveis) — diferente do OLX, que aguenta
várias visitas seguidas na mesma sessão antes de bloquear.

Testado na prática (ver conversa): reaproveitar a mesma sessão/contexto do
navegador bloqueia já na 2ª página. Abrindo um contexto novo (cookies e
fingerprint do zero) a cada navegação, o bloqueio não acontece — cada
visita parece a primeira pro Cloudflare. O custo é cada página/anúncio
levar um pouco mais (abrir e fechar um contexto novo toda vez), mas sem
isso esses sites não dão pra usar de jeito nenhum.
"""
from contextlib import contextmanager
from playwright.sync_api import sync_playwright

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

TITULOS_BLOQUEIO = ("Attention Required", "Cloudflare", "Just a moment")


@contextmanager
def abrir_navegador():
    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        try:
            yield navegador
        finally:
            navegador.close()


@contextmanager
def pagina_nova(navegador):
    """Um contexto (sessão) novo do zero a cada chamada — é isso que evita
    o bloqueio nesses sites."""
    contexto = navegador.new_context(user_agent=USER_AGENT)
    try:
        yield contexto.new_page()
    finally:
        contexto.close()


def bloqueado(pagina) -> bool:
    titulo = pagina.title()
    return any(t in titulo for t in TITULOS_BLOQUEIO)

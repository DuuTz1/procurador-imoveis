"""Busca anúncios de casas para alugar no OLX (Distrito Federal)."""
import json
import re
import time
from contextlib import contextmanager
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from procurador.nucleo import cidades
from procurador.nucleo.condominio import extrair_condominio

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

BASE_URL = "https://www.olx.com.br/imoveis/{modo}/casas/estado-df"
SITE = "OLX"

# Só casa: o OLX não tem uma categoria de terreno/lote confiável (o slug
# "terrenos-e-lotes" cai num fallback genérico, sem filtrar nada de verdade —
# testado na prática).


def build_url(preco_max: int, quartos_min: int, pagina: int, modo: str = "aluguel") -> str:
    # sf=1 = ordenar por "Mais Recentes" (em vez do padrão do site) — garante
    # que a página 1 sempre tem os anúncios mais novos primeiro.
    # ros no OLX é "exatamente N quartos" (5 = "5 ou mais"), não "N ou mais": com
    # ros=3 só vinham casas de 3 quartos e as de 4/5+ nunca apareciam (visto na
    # prática: anúncio de 5+ quartos sumido). Pede cada valor de quartos_min até 5.
    ros = "&".join(f"ros={n}" for n in range(max(quartos_min, 1), 6))
    base = BASE_URL.format(modo=modo)
    return f"{base}?pe={preco_max}&{ros}&o={pagina}&sf=1"


def _preco_para_numero(preco_texto: str) -> int | None:
    numeros = re.sub(r"[^\d]", "", preco_texto)
    return int(numeros) if numeros else None


def _extrair_id(link: str) -> str:
    match = re.search(r"-(\d+)$", link)
    return match.group(1) if match else link


def _parse_pagina(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    anuncios = []
    for card in soup.select("section.olx-adcard"):
        link_el = card.select_one("a.olx-adcard__link")
        preco_el = card.select_one("h3.olx-adcard__price")
        loc_el = card.select_one("p.olx-adcard__location")
        if not link_el or not preco_el:
            continue

        link = link_el.get("href", "").strip()
        if "/imoveis/" not in link:
            # o OLX injeta cards de "buscas em alta" (de qualquer categoria —
            # já vimos celular aparecer) na página de resultado, usando a
            # mesma estrutura HTML dos anúncios de verdade. Um anúncio de
            # imóvel de verdade sempre tem "/imoveis/" no link; esses
            # recomendados não.
            continue
        img_el = card.find("img")
        imagem = img_el.get("src", "").strip() if img_el else ""
        detalhes = {}
        for detalhe in card.select("div.olx-adcard__detail"):
            texto = (detalhe.get("aria-label") or "").strip()
            if "quarto" in texto:
                detalhes["quartos"] = texto.split()[0]
            elif "banheiro" in texto:
                detalhes["banheiros"] = texto.split()[0]
            elif "metro" in texto:
                detalhes["area_m2"] = texto.split()[0]

        preco_texto = preco_el.get_text(strip=True)
        localizacao = loc_el.get_text(" ", strip=True) if loc_el else ""
        anuncios.append({
            "id": _extrair_id(link),
            "site": SITE,
            "titulo": link_el.get("title", "").strip(),
            "preco": preco_texto,
            "preco_num": _preco_para_numero(preco_texto),
            "localizacao": localizacao,
            "cidade": cidades.extrair(SITE, localizacao),
            "area_m2": detalhes.get("area_m2", ""),
            "quartos": detalhes.get("quartos", ""),
            "banheiros": detalhes.get("banheiros", ""),
            "link": link,
            "imagem": imagem,
        })
    return anuncios


@contextmanager
def abrir_navegador():
    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        pagina_browser = navegador.new_page(user_agent=USER_AGENT)
        try:
            yield pagina_browser
        finally:
            navegador.close()


# False quando a última buscar_anuncios parou antes do fim de verdade (limite de
# páginas, erro de rede, bloqueio) — aí a lista é parcial e quem chama não deve
# concluir que o anúncio que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True


def buscar_anuncios(
    pagina_browser, preco_max: int, quartos_min: int, max_paginas: int = 10,
    modo: str = "aluguel",
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA
    ULTIMA_BUSCA_COMPLETA = False
    todos = []
    vistos = set()

    for pagina in range(1, max_paginas + 1):
        url = build_url(preco_max, quartos_min, pagina, modo=modo)
        try:
            pagina_browser.goto(url, timeout=20000)
        except PlaywrightTimeoutError:
            break
        pagina_browser.wait_for_timeout(3000)
        anuncios = _parse_pagina(pagina_browser.content())

        if not anuncios:
            ULTIMA_BUSCA_COMPLETA = pagina > 1  # página 1 vazia é bloqueio, não "fim"
            break

        novos_na_pagina = [a for a in anuncios if a["id"] not in vistos]
        if not novos_na_pagina:
            ULTIMA_BUSCA_COMPLETA = True
            break

        for a in novos_na_pagina:
            vistos.add(a["id"])
            todos.append(a)

        time.sleep(2)

    return todos


def buscar_detalhe(pagina_browser, link: str) -> dict:
    """Abre a página do anúncio e retorna todas as fotos e a descrição completa.

    Depois de poucas visitas seguidas a página de detalhe começa a cair numa
    checagem anti-robô do Cloudflare. Isso é sinalizado em "bloqueado" pra quem
    chamar parar de insistir nessa execução, em vez de piorar o bloqueio.
    """
    vazio = {"fotos": [], "descricao": "", "bloqueado": False, "cidade": ""}

    try:
        pagina_browser.goto(link, wait_until="domcontentloaded", timeout=20000)
    except PlaywrightTimeoutError:
        return vazio

    if "Attention Required" in pagina_browser.title() or "Cloudflare" in pagina_browser.title():
        return {**vazio, "bloqueado": True}

    try:
        condominio = extrair_condominio(pagina_browser.inner_text("body"))
    except Exception:
        condominio = None

    match = re.search(
        r'<script type="application/ld\+json">(.*?)</script>',
        pagina_browser.content(), re.S,
    )
    if not match:
        return vazio

    try:
        dados = json.loads(match.group(1))
    except json.JSONDecodeError:
        return vazio

    objeto = dados.get("Object", {})
    fotos = [img.get("contentUrl") for img in objeto.get("image", []) if img.get("contentUrl")]
    # <br>/<p>/<li> viram quebra de linha (e não espaço): os filtros de texto trabalham por
    # frase, e colar duas linhas ("Aceita pet" + "Não aceita fiador") criava falso positivo
    descricao = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", objeto.get("description", ""))
    descricao = re.sub(r"<[^>]+>", " ", descricao)

    # A localização do card de busca (usada em buscar_anuncios, via
    # p.olx-adcard__location) às vezes é a do PERFIL do anunciante, não a do
    # imóvel — visto na prática: card dizia "Setor Oeste (Gama)", o imóvel de
    # verdade fica em Cidade Ocidental (a "Setor Oeste (Gama)" era só onde o
    # vendedor está cadastrado, mostrado also na seção "Sobre o anunciante").
    # O endereço estruturado da página de detalhe é a fonte confiável.
    # Só vale quando o endereço traz uma cidade de fato (ex: Cidade Ocidental):
    # pra imóvel no DF o OLX põe só "Brasília" ali, mais genérico que a RA do
    # card — usar isso apagava "Taguatinga Sul" etc. e jogava tudo no centro.
    endereco = dados.get("location", {}).get("address", {})
    cidade_real = cidades.normalizar(endereco.get("addressLocality", ""))
    if cidade_real == "Brasília":
        cidade_real = ""

    return {"fotos": fotos, "descricao": descricao, "bloqueado": False, "cidade": cidade_real,
            "condominio": condominio}

"""Busca anúncios de casas para alugar na Invicta Imóveis (Riacho Fundo / Núcleo Bandeirante).

Imobiliária local (não um agregador), sem proteção anti-robô — mesma família de
plataforma do DF Imóveis, então a estrutura do HTML é bem parecida.
"""
import re
import time
import urllib.request
from bs4 import BeautifulSoup

from procurador.nucleo import cidades
from procurador.nucleo.condominio import extrair_condominio

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

BASE = "https://www.invictaimoveis.com.br"
SITE = "Invicta Imóveis"


def _pegar(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


TIPO_PARAM = {"casa": "Casa", "lote": "Lote"}


def build_url(pagina: int, modo: str = "aluguel", tipo_imovel: str = "casa") -> str:
    return f"{BASE}/{modo}/?Tipo={TIPO_PARAM[tipo_imovel]}&pagina={pagina}"


def _numero(texto: str) -> int | None:
    texto = (texto or "").split(",")[0]  # descarta os centavos (4.000,00 -> 4.000)
    numeros = re.sub(r"[^\d]", "", texto)
    return int(numeros) if numeros else None


def _extrair_id(link: str) -> str:
    match = re.search(r"-(\d+)$", link)
    return match.group(1) if match else link


def _parse_pagina(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    anuncios = []
    for card in soup.select("a.new-card"):
        href = card.get("href", "").strip()
        if not href:
            continue
        link = href if href.startswith("http") else BASE + href

        preco_el = card.select_one(".price")
        if not preco_el:
            continue
        preco_num = _numero(preco_el.get_text())

        titulo_el = card.select_one(".new-title")
        localizacao_el = card.select_one(".new-simple")
        img_el = card.select_one(".new-pic img")

        quartos = ""
        for li in card.select("ul.new-details-ul li span"):
            texto = li.get_text(strip=True)
            if "Quarto" in texto:
                quartos = re.sub(r"\D", "", texto)
                break

        area_m2 = ""
        area_el = card.select_one("ul.new-details-ul li span.opcionais")
        if area_el:
            m = re.search(r"([\d,.]+)\s*m", area_el.get_text())
            if m:
                area_m2 = re.sub(r"[^\d]", "", m.group(1).split(",")[0])

        localizacao = localizacao_el.get_text(" ", strip=True) if localizacao_el else ""

        anuncios.append({
            "id": _extrair_id(link),
            "site": SITE,
            "titulo": titulo_el.get_text(strip=True) if titulo_el else "",
            "preco": f"R$ {preco_el.get_text(strip=True).replace('R$', '').strip().split(',')[0]}",
            "preco_num": preco_num,
            "localizacao": localizacao,
            "cidade": cidades.extrair(SITE, localizacao),
            "area_m2": area_m2,
            "quartos": quartos,
            "banheiros": "",
            "link": link,
            "imagem": img_el.get("src", "").strip() if img_el else "",
        })
    return anuncios


# False quando a última buscar_anuncios parou antes do fim de verdade (limite de
# páginas, erro de rede, bloqueio) — aí a lista é parcial e quem chama não deve
# concluir que o anúncio que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True
# True quando o total que o próprio site declara bate com o que foi lido: aí até uma busca
# com 0 resultado é confiável (o anúncio saiu mesmo), e não "suspeita de bloqueio".
ULTIMA_BUSCA_CONFIRMADA = False


_PADRAO_TOTAL = re.compile(r"quantidadeDeImoveisEncontrados\s*=\s*(\d+)")


def _total_do_site(html: str) -> int | None:
    """Total de imóveis que o próprio site diz ter na busca (None se a página não traz)."""
    m = _PADRAO_TOTAL.search(html)
    return int(m.group(1)) if m else None


def buscar_anuncios(
    preco_max: int, quartos_min: int, max_paginas: int = 10,
    modo: str = "aluguel", tipo_imovel: str = "casa",
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA, ULTIMA_BUSCA_CONFIRMADA
    ULTIMA_BUSCA_COMPLETA = ULTIMA_BUSCA_CONFIRMADA = False
    todos = []
    total = None
    for pagina in range(1, max_paginas + 1):
        try:
            html = _pegar(build_url(pagina, modo=modo, tipo_imovel=tipo_imovel))
        except Exception:
            break
        if total is None:
            total = _total_do_site(html)
        anuncios = _parse_pagina(html)
        if not anuncios:
            # página 1 vazia só é "fim" se o próprio site diz 0 imóveis; sem esse total é
            # layout quebrado/erro com status 200 — busca incompleta (não conta ausência)
            ULTIMA_BUSCA_COMPLETA = total == 0 if pagina == 1 else (total is None or len(todos) >= total)
            ULTIMA_BUSCA_CONFIRMADA = ULTIMA_BUSCA_COMPLETA and total is not None
            break
        todos.extend(anuncios)
        time.sleep(1)

    return [
        a for a in todos
        if a["preco_num"] and a["preco_num"] <= preco_max
        and (tipo_imovel == "lote" or (a["quartos"] and int(a["quartos"]) >= quartos_min))
    ]


def buscar_detalhe(link: str) -> dict:
    try:
        html = _pegar(link)
    except Exception:
        return {"fotos": [], "descricao": "", "bloqueado": False}

    # filtra pelo id do anúncio: a página também mostra fotos de imóveis "semelhantes"
    id_anuncio = re.search(r"-(\d+)/?$", link)
    id_anuncio = id_anuncio.group(1) if id_anuncio else r"\d+"
    fotos = list(dict.fromkeys(re.findall(
        r"https://[a-z0-9.-]+/fotos/" + id_anuncio + r"/[a-f0-9]+\.(?:webp|jpe?g|png)", html)))

    descricao = ""
    match = re.search(r'<meta name="description" content="([^"]*)"', html)
    if match:
        descricao = BeautifulSoup(match.group(1), "lxml").get_text(" ", strip=True)

    texto_pagina = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    return {"fotos": fotos, "descricao": descricao, "bloqueado": False,
            "condominio": extrair_condominio(texto_pagina)}

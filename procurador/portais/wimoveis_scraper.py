"""Busca anúncios de casas para alugar no WImóveis (DF).

A busca lê as páginas de listagem com filtros na URL (ver build_url). Cada
página/anúncio abre num contexto de navegador novo, por causa do Cloudflare —
ver procurador/portais/cloudflare_forte.py.
"""
import json
import re
import time

from procurador.nucleo import cidades
from procurador.nucleo.condominio import extrair_condominio
from procurador.portais.cloudflare_forte import abrir_navegador, pagina_nova, bloqueado

SITE = "WImóveis"

SEGMENTO = {
    "casa": "casas",
    "lote": "terrenos",
}


# Filtros de URL descobertos pelo campo "listingUrl" que a própria API de busca do
# site devolve: preço máximo (price=,N), quartos mínimos (mais-de-3-quartos =
# "3 ou mais", testado 202+246+221=669), área (totalArea=min,max) e ordenação.
# Paginação é "&page=N" — "?pagina=N" (usado antes) é IGNORADO pelo site, que
# devolvia quase sempre a mesma página (6 páginas = 72 anúncios distintos de 180;
# com page=N, 4 páginas = 106 de 106). A API em si é bloqueada pro navegador
# automatizado (Cloudflare 403), então a busca lê a página HTML com esses filtros.
MARGEM_PRECO_URL = 1.2  # teto folgado; o corte exato é feito aqui


def build_url(pagina: int = 1, modo: str = "aluguel", tipo_imovel: str = "casa",
              preco_max: int = 0, quartos_min: int = 0, area_min: int = 0, area_max: int = 0) -> str:
    caminho = f"https://www.wimoveis.com.br/{modo}/{SEGMENTO[tipo_imovel]}/df"
    if tipo_imovel == "casa" and quartos_min > 1:
        caminho += f"/mais-de-{quartos_min}-quartos"
    params = ["sort=more_recent"]
    if preco_max:
        params.append(f"price=,{int(preco_max * MARGEM_PRECO_URL)}")
    if area_min or area_max:
        params += ["areaUnit=1", f"totalArea={area_min or ''},{area_max or ''}"]
    if pagina > 1:
        params.append(f"page={pagina}")
    return caminho + "?" + "&".join(params)

_JS_CARDS = """
() => {
  const precos = document.querySelectorAll('[data-qa="POSTING_CARD_PRICE"]');
  const resultado = [];
  precos.forEach(el => {
    const card = el.closest('div[data-to-posting]') || el.closest('a') || el.parentElement?.parentElement?.parentElement;
    if (!card) return;
    const link = card.querySelector('a[data-to-posting]') || card.querySelector('a[href]') || card.closest('a');
    const get = (sel) => { const e = card.querySelector(sel); return e ? e.innerText.trim() : null; };
    resultado.push({
      href: link ? link.href : null,
      preco: get('[data-qa="POSTING_CARD_PRICE"]'),
      titulo: get('[data-qa="POSTING_CARD_DESCRIPTION"]') || get('h2') || get('h3'),
      local: get('[data-qa="POSTING_CARD_LOCATION"]'),
      features: get('[data-qa="POSTING_CARD_FEATURES"]'),
    });
  });
  return resultado;
}
"""


def _numero(texto: str | None) -> int | None:
    numeros = re.sub(r"[^\d]", "", texto or "")
    return int(numeros) if numeros else None


def _extrair_id(link: str) -> str:
    match = re.search(r"-(\d+)\.html", link)
    return match.group(1) if match else link


def _localizacao(local_bruto: str | None) -> str:
    """local vem como "Bairro, Cidade" — inverte pra "Cidade, Bairro"."""
    if not local_bruto:
        return ""
    partes = [p.strip() for p in local_bruto.split(",") if p.strip()]
    return ", ".join(reversed(partes)) if partes else local_bruto


def _extrair_do_features(features: str | None, padrao: str) -> int | None:
    if not features:
        return None
    match = re.search(padrao, features)
    return int(match.group(1)) if match else None


def _montar_anuncio(card: dict) -> dict | None:
    if not card.get("href") or not card.get("preco"):
        return None
    features = card.get("features") or ""
    quartos = _extrair_do_features(features, r"(\d+)\s*quarto")
    banheiros = _extrair_do_features(features, r"(\d+)\s*ban")
    area = _extrair_do_features(features, r"(\d+)\s*m")
    localizacao = _localizacao(card.get("local"))
    return {
        "id": _extrair_id(card["href"]),
        "site": SITE,
        "titulo": (card.get("titulo") or "Imóvel").split("\n")[0],
        "preco": card["preco"].strip(),
        "preco_num": _numero(card["preco"]),
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": area or "",
        "quartos": str(quartos or ""),
        "banheiros": str(banheiros or ""),
        "link": card["href"].split("?")[0],
        "imagem": "",
    }


# False quando a última buscar_anuncios parou antes do fim de verdade (erro,
# bloqueio) — aí a lista é parcial e quem chama não deve concluir que o anúncio
# que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True

_PADRAO_TOTAL = re.compile(r"^([\d.]+)\s")


def _ler_pagina(navegador, url: str):
    """(cards, título) — uma retentativa com contexto novo se falhar/bloquear."""
    for _ in range(2):
        with pagina_nova(navegador) as pg:
            try:
                pg.goto(url, timeout=25000)
                pg.wait_for_timeout(3500)
                if not bloqueado(pg):
                    return pg.evaluate(_JS_CARDS), pg.title()
            except Exception:
                pass
        time.sleep(5)
    return None, ""


def buscar_anuncios(
    preco_max: int, quartos_min: int, max_paginas: int = 250,
    modo: str = "aluguel", tipo_imovel: str = "casa", area_min: int = 0, area_max: int = 0,
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA
    ULTIMA_BUSCA_COMPLETA = False
    resultados = []
    vistos = set()
    total = None

    with abrir_navegador() as navegador:
        for pagina in range(1, max_paginas + 1):
            cards, titulo = _ler_pagina(navegador, build_url(
                pagina, modo=modo, tipo_imovel=tipo_imovel, preco_max=preco_max,
                quartos_min=quartos_min, area_min=area_min, area_max=area_max))
            if cards is None:
                break  # erro/bloqueio: incompleta
            if total is None:
                m = _PADRAO_TOTAL.search(titulo or "")
                total = int(m.group(1).replace(".", "")) if m else None
            if not cards:
                ULTIMA_BUSCA_COMPLETA = pagina > 1
                break

            novos = 0
            for card in cards:
                anuncio = _montar_anuncio(card)
                if not anuncio or anuncio["id"] in vistos:
                    continue
                vistos.add(anuncio["id"])
                novos += 1
                if anuncio["preco_num"] and anuncio["preco_num"] > preco_max:
                    continue
                if tipo_imovel != "lote" and (_numero(anuncio["quartos"]) or 0) < quartos_min:
                    continue
                resultados.append(anuncio)

            if total is not None and len(vistos) >= total:
                ULTIMA_BUSCA_COMPLETA = True
                break
            if not novos:
                break  # página repetida: não é fim confirmado
            time.sleep(1)

    return resultados


def buscar_detalhe(link: str) -> dict:
    vazio = {"fotos": [], "descricao": "", "bloqueado": False}

    with abrir_navegador() as navegador:
        with pagina_nova(navegador) as pg:
            try:
                pg.goto(link, timeout=20000)
                pg.wait_for_timeout(3000)
            except Exception:
                return vazio

            if bloqueado(pg):
                return {**vazio, "bloqueado": True}

            try:
                texto = pg.evaluate(
                    "Array.from(document.querySelectorAll(\"script[type='application/ld+json']\"))"
                    ".map(s => s.textContent).find(t => t.includes('\"description\"') && !t.includes('\"BreadcrumbList\"'))"
                )
                dados = json.loads(texto) if texto else {}
                fotos = pg.evaluate(
                    "Array.from(document.querySelectorAll('img')).map(i => i.src)"
                    ".filter(s => s.includes('imovelwebcdn') && s.includes('/avisos/'))"
                )
                texto_visivel = pg.inner_text("body")
            except Exception:
                return vazio

    descricao = dados.get("description", "")
    fotos_unicas = list(dict.fromkeys(fotos))
    return {"fotos": fotos_unicas, "descricao": descricao, "bloqueado": False,
            "condominio": extrair_condominio(texto_visivel)}

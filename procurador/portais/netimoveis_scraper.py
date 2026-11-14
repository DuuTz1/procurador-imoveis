"""Busca anúncios de casas para alugar no Netimóveis (DF).

Sem proteção anti-robô (nem Cloudflare) — mas é uma aplicação React que só
mostra os dados depois de renderizar no navegador, então precisa de
Playwright (sessão normal, reaproveitada — ao contrário do ZAP/WImóveis,
aqui não tem bloqueio nenhum mesmo revisitando várias vezes seguidas).

Inventário de "casas para alugar" no DF é pequeno (só ~21 no total quando
testado) e sem paginação visível — parece que é tudo que existe numa
página só. A maior parte é de padrão alto (R$8mil+), então o volume que
sobra depois do filtro de preço tende a ser bem baixo.
"""
import json
import re
import time
import urllib.request

from procurador.nucleo import cidades
from procurador.nucleo.condominio import extrair_condominio

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

SITE = "Netimóveis"

SEGMENTO_URL = {
    ("aluguel", "casa"): "locacao/distrito-federal/brasilia/casa",
    ("venda", "casa"): "venda/distrito-federal/brasilia/casa",
    ("venda", "lote"): "venda/distrito-federal/brasilia/terreno",
}


def build_url(modo: str = "aluguel", tipo_imovel: str = "casa") -> str:
    return f"https://www.netimoveis.com/{SEGMENTO_URL[(modo, tipo_imovel)]}"

_JS_CARDS = """
() => {
  const links = Array.from(document.querySelectorAll("a[href*='/imovel/']"));
  const vistos = new Set();
  const resultado = [];
  links.forEach(a => {
    if (vistos.has(a.href)) return;
    let el = a;
    for (let i = 0; i < 6 && el; i++) {
      if (el.innerText && el.innerText.includes('R$')) break;
      el = el.parentElement;
    }
    if (!el || !el.innerText.includes('R$')) return;
    vistos.add(a.href);
    resultado.push({ href: a.href, texto: el.innerText.replace(/\\s+/g, ' ').trim() });
  });
  return resultado;
}
"""


def _extrair_id(href: str) -> str:
    match = re.search(r"/imovel/[^/]+/(\d+)", href)
    return match.group(1) if match else href


def _bairro_da_url(href: str) -> str:
    match = re.search(r"[?&]localizacao=distrito-federal-brasilia-([a-z0-9-]+)", href)
    if not match:
        return ""
    return match.group(1).replace("-", " ").title()


def _montar_anuncio(card: dict) -> dict | None:
    texto = card["texto"]
    m_id = re.search(r"C[oó]digo:\s*(\d+)", texto)
    m_preco = re.search(r"C[oó]digo:\s*\d+\s*R\$\s*([\d.]+)", texto)
    m_quartos = re.search(r"Quantidade de quartos\s*(\d+)", texto)
    if not m_id or not m_preco:
        return None

    m_banheiros = re.search(r"Quantidade de banheiros\s*(\d+)", texto)
    m_area = re.search(r"Tamanho do im[oó]vel\s*(\d+)\s*m", texto)
    # cobre "Casa para alugar/comprar..." e "Lote-Área-Terreno para comprar..."
    titulo_match = re.search(
        r"((?:Casa|Lote-Área-Terreno) para (?:alugar|comprar).*?)(?:Tamanho do im[oó]vel|Quantidade de)", texto)

    preco_num = int(m_preco.group(1).replace(".", ""))
    bairro = _bairro_da_url(card["href"])
    localizacao = f"Brasília, {bairro}" if bairro else "Brasília"

    return {
        "id": m_id.group(1),
        "site": SITE,
        "titulo": (titulo_match.group(1).strip() if titulo_match else "Imóvel"),
        "preco": f"R$ {preco_num:,}".replace(",", "."),
        "preco_num": preco_num,
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": m_area.group(1) if m_area else "",
        "quartos": m_quartos.group(1) if m_quartos else "",
        "banheiros": m_banheiros.group(1) if m_banheiros else "",
        "link": card["href"].split("?")[0],
        "imagem": "",
    }


# A listagem do site carrega via API JSON (POST /Listagem/Buscar) — a mesma que a
# página chama. Antes o scraper lia só os cards da 1ª página renderizada (21
# anúncios): na venda de casa, com 392 no total, as 21 primeiras eram todas acima
# do preço e a busca voltava SEMPRE 0. A API aceita preço máximo, quartos MÍNIMOS
# (testado: quartos=3 traz 3 a 10) e área, pagina de verdade e não pede navegador.
API = "https://www.netimoveis.com/Listagem/Buscar"
TRANSACAO_API = {"aluguel": "locacao", "venda": "venda"}
TIPO_API = {"casa": "casa", "lote": "terreno"}
MARGEM_PRECO_API = 1.2  # teto folgado; o corte exato é feito aqui
FOTOS_BASE = "https://img.netimoveis.com/fotos-imoveis/"

# False quando a última buscar_anuncios parou antes do fim (erro de rede etc.)
ULTIMA_BUSCA_COMPLETA = True


def _chamar_api(corpo: dict) -> dict:
    req = urllib.request.Request(API, data=json.dumps(corpo).encode(), headers={
        "User-Agent": USER_AGENT, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _montar_da_api(im: dict) -> dict:
    preco_num = _numero(im.get("valorImovel"))
    localizacao = ", ".join(x for x in (im.get("cidade") or "Brasília", im.get("bairro")) if x)
    fotos = im.get("fotos") or []
    return {
        "id": str(im["imovel_id"]),
        "site": SITE,
        "titulo": im.get("titulo") or "Imóvel",
        "preco": f"R$ {preco_num:,}".replace(",", ".") if preco_num else "",
        "preco_num": preco_num,
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": str(_numero(im.get("areaRealPrivativa")) or ""),
        "quartos": str(im.get("quartos") or ""),
        "banheiros": str(im.get("banhos") or ""),
        "link": "https://www.netimoveis.com" + (im.get("link") or "").split("?")[0],
        "imagem": FOTOS_BASE + fotos[0]["foto"] if fotos else "",
    }


def buscar_anuncios(
    preco_max: int, quartos_min: int, modo: str = "aluguel", tipo_imovel: str = "casa",
    max_paginas: int = 200, area_min: int = 0, area_max: int = 0,
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA
    ULTIMA_BUSCA_COMPLETA = False
    corpo = {
        "transacao": TRANSACAO_API[modo], "tipos": [TIPO_API[tipo_imovel]],
        "urlLocalidade": ["BR-DF-brasilia---"], "registrosPorPagina": 21,
        "formato": "lista", "coordenadas": [],
        "valorImovelMax": int(preco_max * MARGEM_PRECO_API),
    }
    if tipo_imovel == "casa" and quartos_min > 0:
        corpo["quartos"] = quartos_min
    if area_min:
        corpo["areaMinima"] = area_min
    if area_max:
        corpo["areaMaxima"] = area_max

    resultados = {}
    vistos = set()
    for pagina in range(1, max_paginas + 1):
        dados = None
        for _ in range(2):  # uma retentativa por página
            try:
                dados = _chamar_api({**corpo, "pagina": pagina})
                break
            except Exception:
                time.sleep(5)
        if not dados or dados.get("erro"):
            break
        imoveis = dados.get("imovelCampos") or []
        for im in imoveis:
            a = _montar_da_api(im)
            vistos.add(a["id"])
            if not a["preco_num"] or a["preco_num"] > preco_max:
                continue
            if tipo_imovel != "lote" and (_numero(a["quartos"]) or 0) < quartos_min:
                continue
            resultados[a["id"]] = a
        total = dados.get("quantidadeTotalImoveis") or 0
        if not imoveis or len(vistos) >= total:
            ULTIMA_BUSCA_COMPLETA = True
            break
        time.sleep(0.5)

    return list(resultados.values())


def _numero(texto) -> int | None:
    numeros = re.sub(r"[^\d]", "", str(texto or ""))
    return int(numeros) if numeros else None


def buscar_detalhe(link: str) -> dict:
    from playwright.sync_api import sync_playwright

    vazio = {"fotos": [], "descricao": "", "bloqueado": False}

    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        pagina = navegador.new_page(user_agent=USER_AGENT)
        try:
            pagina.goto(link, timeout=20000)
            pagina.wait_for_timeout(3000)
            texto = pagina.evaluate("document.body.innerText")
            fotos = pagina.evaluate(
                "Array.from(document.querySelectorAll('img')).map(i => i.src)"
                ".filter(s => s.includes('img.netimoveis.com/fotos-imoveis'))"
            )
        except Exception:
            navegador.close()
            return vazio
        navegador.close()

    # a descrição livre fica entre o "Código do imóvel:" (sempre presente)
    # e a seção da imobiliária associada — não tem um rótulo "Descrição"
    # fixo pra todo anúncio, então usa esses dois pontos como âncora.
    inicio = texto.find("Código do imóvel:")
    fim = texto.find("ASSOCIADA", inicio if inicio >= 0 else 0)
    if inicio >= 0 and fim > inicio:
        descricao = texto[inicio:fim]
    else:
        descricao = texto[:2000]

    fotos_unicas = list(dict.fromkeys(fotos))
    return {"fotos": fotos_unicas, "descricao": descricao, "bloqueado": False,
            "condominio": extrair_condominio(texto)}

"""Busca anúncios de casas para alugar no Chaves na Mão (DF).

Sem proteção anti-robô nenhuma — nem Cloudflare. Os dados vêm prontos em
JSON estruturado (ld+json) na própria página de busca (preço, quartos,
banheiros, área, até latitude/longitude), e a descrição completa já vem em
HTML puro na página de detalhe — não precisa de navegador pra nada aqui.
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

BASE = "https://www.chavesnamao.com.br"
SITE = "Chaves na Mão"


def _pegar(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


SEGMENTO = {
    ("aluguel", "casa"): "casas-para-alugar",
    ("venda", "casa"): "casas-a-venda",
    ("venda", "lote"): "terrenos-a-venda",
}


def build_url(pagina: int, modo: str = "aluguel", tipo_imovel: str = "casa") -> str:
    segmento = SEGMENTO[(modo, tipo_imovel)]
    sufixo = "" if pagina <= 1 else f"?pg={pagina}"
    return f"{BASE}/{segmento}/df-brasilia/{sufixo}"


def _extrair_lista(html: str) -> list[dict] | None:
    for bloco in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        if "RealEstateListing" not in bloco:
            continue
        try:
            dados = json.loads(bloco)
        except json.JSONDecodeError:
            continue
        return dados.get("offers", {}).get("itemListElement", [])
    return None


def _extrair_id(link: str) -> str:
    match = re.search(r"/id-(\d+)/", link)
    return match.group(1) if match else link


def _localizacao(item_oferecido: dict) -> str:
    endereco = item_oferecido.get("address") or {}
    bairro = endereco.get("addressLocality", "")
    return f"Brasília, {bairro}" if bairro else "Brasília"


def _montar_anuncio(item: dict) -> dict | None:
    link = item.get("url")
    oferecido = item.get("itemOffered") or {}
    if not link or not oferecido:
        return None

    preco_num = int(item["price"]) if str(item.get("price", "")).isdigit() else None
    localizacao = _localizacao(oferecido)
    area = (oferecido.get("floorSize") or {}).get("unitText", "")
    geo = oferecido.get("geo") or {}

    return {
        "id": _extrair_id(link),
        "site": SITE,
        "titulo": item.get("name", "Casa para alugar"),
        "preco": f"R$ {preco_num:,}".replace(",", ".") if preco_num else "",
        "preco_num": preco_num,
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": re.sub(r"[^\d]", "", area) or "",
        "quartos": str(oferecido.get("numberOfBedrooms", "")),
        "banheiros": str(oferecido.get("numberOfBathroomsTotal", "")),
        "link": link_canonico(link),
        "imagem": oferecido.get("image", ""),
        "_lat": geo.get("latitude"),
        "_lng": geo.get("longitude"),
    }


# False quando a última buscar_anuncios parou antes do fim de verdade (limite de
# páginas, erro de rede, bloqueio) — aí a lista é parcial e quem chama não deve
# concluir que o anúncio que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True


def buscar_anuncios(
    preco_max: int, quartos_min: int, max_paginas: int = 60,
    modo: str = "aluguel", tipo_imovel: str = "casa",
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA
    ULTIMA_BUSCA_COMPLETA = False
    resultados = []
    vistos = set()

    for pagina in range(1, max_paginas + 1):
        try:
            html = _pegar(build_url(pagina, modo=modo, tipo_imovel=tipo_imovel))
        except Exception:
            break

        itens = _extrair_lista(html)
        if not itens:
            ULTIMA_BUSCA_COMPLETA = True
            break

        # conta id NOVO, passe ou não no filtro: antes contava só os que passavam,
        # e uma página inteira acima do preço encerrava a busca com mais páginas pela frente
        novos_na_pagina = 0
        for item in itens:
            anuncio = _montar_anuncio(item)
            if not anuncio or anuncio["id"] in vistos:
                continue
            vistos.add(anuncio["id"])
            novos_na_pagina += 1
            if anuncio["preco_num"] and anuncio["preco_num"] > preco_max:
                continue
            if tipo_imovel != "lote":
                quartos_num = int(anuncio["quartos"]) if anuncio["quartos"].isdigit() else 0
                if quartos_num < quartos_min:
                    continue
            resultados.append(anuncio)

        if novos_na_pagina == 0:
            ULTIMA_BUSCA_COMPLETA = True
            break
        time.sleep(0.5)

    return resultados


def link_canonico(link: str) -> str:
    """A busca às vezes monta o link com hífen duplo ("aguas-claras--RS3500"); nesse
    endereço o servidor devolve só o esqueleto da página (sem descrição nem fotos —
    o navegador corrige o endereço via JS, o scraper não). Com hífen simples vem tudo."""
    return re.sub(r"-{2,}", "-", link)


def buscar_detalhe(link: str) -> dict:
    vazio = {"fotos": [], "descricao": "", "bloqueado": False}
    try:
        html = _pegar(link_canonico(link))
    except Exception:
        return vazio

    match = re.search(r'aria-label="descrição">(.*?)</p>', html, re.S)
    # <br> vira quebra de linha (os filtros de texto trabalham por frase)
    descricao = re.sub(r"(?i)<br\s*/?>", "\n", match.group(1)) if match else ""
    descricao = re.sub(r"<[^>]+>", " ", descricao)
    descricao = re.sub(r"[ \t]+", " ", descricao).strip()

    fotos = re.findall(r'https://www\.chavesnamao\.com\.br/imn/1200x0800/[^\s"\']+\.(?:jpg|jpeg|png|webp)', html)
    fotos_unicas = list(dict.fromkeys(fotos))

    texto_pagina = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    return {"fotos": fotos_unicas, "descricao": descricao, "bloqueado": False,
            "condominio": extrair_condominio(texto_pagina)}

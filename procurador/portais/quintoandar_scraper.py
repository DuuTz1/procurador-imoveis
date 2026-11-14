"""Busca anúncios de casas para alugar no QuintoAndar (DF e entorno).

QuintoAndar não filtra por tipo de imóvel na busca por coordenadas (devolve
apartamentos, studios e casas misturados, só com id e lat/lng) — então é
preciso abrir cada anúncio pra saber o tipo e os detalhes. Ao contrário do OLX,
não há bloqueio por excesso de visitas (testado com 38 seguidas sem problema).

Pra não reabrir centenas de anúncios que não são casas a cada execução, os ids
já verificados (deram match ou não) ficam guardados em `quintoandar_ids_vistos.txt`.
"""
import json
import os
import re
import time
import urllib.request
from bs4 import BeautifulSoup

from procurador.nucleo import cidades
from procurador.nucleo import caminhos

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

SITE = "QuintoAndar"

# bounding box cobrindo o DF e as cidades do entorno (GO) mais próximas
VIEWPORT = {"north": -15.4, "south": -16.1, "east": -47.3, "west": -48.4}
CENTRO = {"lat": -15.826691, "lng": -47.92182039999999}

CAMINHO_IDS_VISTOS = {
    "aluguel": caminhos.arquivo("quintoandar_ids_vistos.txt"),
    "venda": caminhos.arquivo("quintoandar_ids_vistos_venda.txt"),
}

API_COORDENADAS = "https://apigw.prod.quintoandar.com.br/house-listing-search/v2/search/coordinates"

BUSINESS_CONTEXT = {"aluguel": "RENT", "venda": "SALE"}
SUFIXO_LINK = {"aluguel": "alugar", "venda": "comprar"}


def _pegar(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _carregar_ids_vistos(modo: str = "aluguel") -> set[str]:
    caminho = CAMINHO_IDS_VISTOS[modo]
    if not os.path.exists(caminho):
        return set()
    with open(caminho, encoding="utf-8") as f:
        return {linha.strip() for linha in f if linha.strip()}


def _marcar_id_visto(id_: str, modo: str = "aluguel") -> None:
    with open(CAMINHO_IDS_VISTOS[modo], "a", encoding="utf-8") as f:
        f.write(id_ + "\n")


def _buscar_ids_candidatos(modo: str = "aluguel") -> list[str]:
    params = (
        "fields%5B0%5D=location"
        "&context.deviceId=procurador-imoveis"
        "&context.listShowing=true&context.mapShowing=true&context.numPhotos=12"
        "&context.isSSR=false&filters.enableFlexibleSearch=true"
        f"&filters.businessContext={BUSINESS_CONTEXT[modo]}"
        f"&filters.location.coordinate.lat={CENTRO['lat']}&filters.location.coordinate.lng={CENTRO['lng']}"
        f"&filters.location.viewport.north={VIEWPORT['north']}&filters.location.viewport.south={VIEWPORT['south']}"
        f"&filters.location.viewport.east={VIEWPORT['east']}&filters.location.viewport.west={VIEWPORT['west']}"
        "&filters.location.countryCode=BR&filters.availability=ANY&filters.occupancy=ANY&filters.origin=HYBRID"
    )
    global ULTIMA_BUSCA_COMPLETA
    ULTIMA_BUSCA_COMPLETA = False
    corpo = _pegar(f"{API_COORDENADAS}?{params}")
    dados = json.loads(corpo)
    hits = dados.get("hits", {})
    ids = [h["_id"] for h in hits.get("hits", [])]
    # a API devolve a lista inteira do que está no ar na região (total informado ==
    # recebidos, testado) — então dá pra usar na checagem de presença
    total = (hits.get("total") or {}).get("value")
    ULTIMA_BUSCA_COMPLETA = bool(ids) and not dados.get("engine_timed_out") and total == len(ids)
    return ids


def _extrair_info(html: str) -> dict | None:
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not match:
        return None
    try:
        dados = json.loads(match.group(1))
        return dados["props"]["pageProps"]["initialState"]["house"]["houseInfo"]
    except (json.JSONDecodeError, KeyError):
        return None


def _preco_do_anuncio(info: dict, modo: str) -> int:
    if modo == "venda":
        return info.get("salePrice") or 0
    # QuintoAndar anuncia o valor "de vitrine" (só o aluguel), mas o que realmente
    # se paga por mês inclui IPTU, seguro obrigatório e taxa de serviço do
    # QuintoAndar — totalCost já vem com tudo somado.
    return info.get("totalCost") or info.get("rentPrice") or 0


def _montar_anuncio(info: dict, modo: str = "aluguel") -> dict:
    endereco = info.get("address") or {}
    cidade_bruta = endereco.get("city", "")
    bairro = endereco.get("neighborhood", "")
    localizacao = f"{cidade_bruta}, {bairro}" if bairro else cidade_bruta

    fotos = [f"https://www.quintoandar.com.br/img/xlg/{f['url']}" for f in (info.get("photos") or [])]

    gerada = info.get("generatedDescription") or {}
    titulo = gerada.get("longDescription") or gerada.get("shortRentDescription") \
        or gerada.get("shortSaleDescription") or f"Casa {info.get('bedrooms', '?')} quartos em {bairro}"
    descricao = gerada.get("longDescription") or gerada.get("shortRentDescription") \
        or gerada.get("shortSaleDescription") or ""

    link = f"https://www.quintoandar.com.br/imovel/{info['id']}/{SUFIXO_LINK[modo]}"
    preco = _preco_do_anuncio(info, modo)

    return {
        "id": str(info["id"]),
        "site": SITE,
        "titulo": titulo,
        "preco": f"R$ {preco:,}".replace(",", "."),
        "preco_num": preco,
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": str(info.get("area", "")),
        "quartos": str(info.get("bedrooms", "")),
        "banheiros": str(info.get("bathrooms", "")),
        "link": link,
        "imagem": fotos[0] if fotos else "",
        "_tipo": info.get("type", ""),
        "_aceita_pets": info.get("acceptsPets"),
        "_fotos": fotos,
        "_descricao": descricao,
    }


# "CasaCondominio" é casa em condomínio — antes só "Casa" passava e essas eram
# descartadas como se fossem apartamento (29 no aluguel do DF, visto na prática).
TIPOS_CASA = {"Casa", "CasaCondominio"}

# Ids de TODOS os anúncios no ar na última busca (não só os novos) — usado pela
# checagem de presença, já que buscar_anuncios só devolve os ainda não vistos.
ULTIMOS_IDS_NO_AR: set[str] = set()
ULTIMA_BUSCA_COMPLETA = True


def buscar_anuncios(preco_max: int, quartos_min: int, modo: str = "aluguel") -> list[dict]:
    global ULTIMOS_IDS_NO_AR
    ids_candidatos = _buscar_ids_candidatos(modo=modo)
    ULTIMOS_IDS_NO_AR = set(ids_candidatos)
    ids_vistos = _carregar_ids_vistos(modo=modo)
    novos_ids = [i for i in ids_candidatos if i not in ids_vistos]

    resultados = []
    for id_ in novos_ids:
        try:
            html = _pegar(f"https://www.quintoandar.com.br/imovel/{id_}/{SUFIXO_LINK[modo]}")
            info = _extrair_info(html)
        except Exception:
            # erro de rede/timeout: NÃO marca como visto, senão o anúncio nunca
            # mais seria tentado (só ids novos passam por aqui) e sumia de vez
            continue
        if not info:
            continue  # página sem os dados (captcha/layout) — mesma lógica, tenta de novo depois

        if info.get("type") not in TIPOS_CASA:
            _marcar_id_visto(id_, modo=modo)  # tipo não muda: rejeição permanente
            continue
        preco = _preco_do_anuncio(info, modo)
        # Aluguel: preço/quartos mudam (casa acima do teto hoje pode baixar), então a rejeição
        # NÃO é permanente — reavalia a cada busca (poucas dezenas de páginas). Venda tem
        # milhares de casas acima do teto: reabrir todas a cada busca não compensa.
        permanente = modo != "aluguel"
        if not preco or preco > preco_max:
            if permanente:
                _marcar_id_visto(id_, modo=modo)
            continue
        if not info.get("bedrooms") or info["bedrooms"] < quartos_min:
            if permanente:
                _marcar_id_visto(id_, modo=modo)
            continue

        _marcar_id_visto(id_, modo=modo)
        resultados.append(_montar_anuncio(info, modo=modo))
        time.sleep(0.3)

    return resultados


def buscar_detalhe(link: str) -> dict:
    try:
        html = _pegar(link)
        info = _extrair_info(html)
    except Exception:
        info = None

    if not info:
        return {"fotos": [], "descricao": "", "bloqueado": False}

    fotos = [f"https://www.quintoandar.com.br/img/xlg/{f['url']}" for f in (info.get("photos") or [])]
    gerada = info.get("generatedDescription") or {}
    descricao = gerada.get("longDescription") or gerada.get("shortRentDescription") or ""
    if info.get("acceptsPets") is False:
        descricao += " (não aceita animais de estimação)"

    return {"fotos": fotos, "descricao": descricao, "bloqueado": False}

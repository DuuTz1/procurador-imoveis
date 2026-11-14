"""Busca anúncios de casas para alugar no ZAP Imóveis (DF).

O ZAP não tem parâmetro de URL confiável pra preço/quartos (testado — o
filtro é só na interface), então a filtragem de preço/quartos é feita aqui
mesmo depois de pegar os dados. Bloqueia (Cloudflare) já na segunda
requisição dentro da mesma sessão de navegador — ver procurador/portais/cloudflare_forte.py
pra como isso é contornado (contexto novo por página).
"""
import json
import re
import time

from procurador.nucleo import cidades
from procurador.nucleo.condominio import extrair_condominio
from procurador.portais.cloudflare_forte import abrir_navegador, pagina_nova, bloqueado

SITE = "ZAP Imóveis"

# categoria de terreno tem um slug próprio (não é só "terrenos") — achado
# navegando o filtro "Tipo de imóvel" do site, testado na prática (o slug
# "óbvio" "terrenos-e-lotes" cai num fallback genérico sem filtrar nada).
SEGMENTO = {
    "casa": "casas",
    "lote": "terrenos-lotes-condominios",
}


# Filtros de URL testados contra o total que o site informa no topo da busca:
# precoMaximo funciona; quartos=3 é "exatamente 3" e quartos=4 é "4 ou mais"
# (veio casa de 10 quartos), então 3+ = "3,4"; areaMinima/areaMaxima funcionam.
# Sem isso o site lista todos os preços e o scan só via as 8 primeiras páginas.
MARGEM_PRECO_URL = 1.2  # teto folgado na URL; o corte exato é feito aqui


def _quartos_param(quartos_min: int) -> str:
    if quartos_min <= 1:
        return ""
    return ",".join(str(n) for n in range(min(quartos_min, 4), 5))


def build_url(pagina: int, modo: str = "aluguel", tipo_imovel: str = "casa",
              preco_max: int = 0, quartos_min: int = 0, area_min: int = 0, area_max: int = 0) -> str:
    segmento = SEGMENTO[tipo_imovel]
    url = f"https://www.zapimoveis.com.br/{modo}/{segmento}/df+brasilia/?pagina={pagina}"
    if preco_max:
        url += f"&precoMaximo={int(preco_max * MARGEM_PRECO_URL)}"
    if tipo_imovel == "casa" and _quartos_param(quartos_min):
        url += f"&quartos={_quartos_param(quartos_min)}"
    if area_min:
        url += f"&areaMinima={area_min}"
    if area_max:
        url += f"&areaMaxima={area_max}"
    return url

# innerText devolve "" para card que o navegador ainda não renderizou (content-visibility:
# cards fora da tela — ~2/3 deles): o conteúdo está no DOM, só não no innerText. Sem esse
# plano B, esses cards eram descartados em silêncio (57 resultados declarados, 18 lidos) e a
# busca ainda saía "completa". O fallback junta os nós de texto, uma linha por nó, no mesmo
# formato do innerText.
_JS_CARDS = """
() => {
  const texto = (e) => {
    if (!e) return null;
    const t = e.innerText.trim();
    if (t) return t;
    const partes = [];
    const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) { const v = w.currentNode.textContent.trim(); if (v) partes.push(v); }
    return partes.join('\\n');
  };
  const precos = document.querySelectorAll('[data-cy="rp-cardProperty-price-txt"]');
  const resultado = [];
  precos.forEach(el => {
    const card = el.closest('a[href*="/imovel/"]');
    if (!card) return;
    const get = (sel) => texto(card.querySelector(sel));
    resultado.push({
      href: card.href,
      preco: get('[data-cy="rp-cardProperty-price-txt"]'),
      local: get('[data-cy="rp-cardProperty-location-txt"]'),
      quartos: get('[data-cy="rp-cardProperty-bedroomQuantity-txt"]'),
      banheiros: get('[data-cy="rp-cardProperty-bathroomQuantity-txt"]'),
      area: get('[data-cy="rp-cardProperty-propertyArea-txt"]'),
    });
  });
  return resultado;
}
"""


def _numero(texto: str | None) -> int | None:
    numeros = re.sub(r"[^\d]", "", texto or "")
    return int(numeros) if numeros else None


def _extrair_id(link: str) -> str:
    match = re.search(r"id-(\d+)", link)
    return match.group(1) if match else link


def _linhas_local(local_bruto: str | None) -> list[str]:
    return [l.strip() for l in (local_bruto or "").split("\n") if l.strip()]


def _localizacao(local_bruto: str | None) -> str:
    """local vem como "Casa para alugar com ... em\nBairro, Cidade" — a
    última linha é "Bairro, Cidade", que inverte pra "Cidade, Bairro"
    (convenção que cidades.extrair() espera pro caso genérico)."""
    linhas = _linhas_local(local_bruto)
    if not linhas:
        return ""
    partes = [p.strip() for p in linhas[-1].split(",") if p.strip()]
    return ", ".join(reversed(partes)) if partes else linhas[-1]


def _titulo_do_link(href: str) -> str:
    """Monta um título a partir do link (".../aluguel-apartamento-3-quartos-
    .../") — usado quando o "local" do card não tem a frase descritiva
    (só "Bairro, Cidade"), porque aí não dava pra saber nem o tipo do
    imóvel (casa/apartamento) só pelo título."""
    slug = href.split("?")[0].rstrip("/").split("/")[-1]  # sem a query ("?source=ranking..."), que virava o título
    slug = re.sub(r"-id-\d+$", "", slug)
    slug = re.sub(r"^(aluguel|venda)-", "", slug)
    texto = " ".join(slug.split("-")).strip()
    return (texto[:1].upper() + texto[1:]) if texto else "Imóvel"


def _titulo(local_bruto: str | None, href: str) -> str:
    linhas = _linhas_local(local_bruto)
    # com só 1 linha, "local" virou só "Bairro, Cidade" (sem a frase que
    # normalmente diz o tipo do imóvel) — o link é mais confiável aqui.
    if len(linhas) < 2:
        return _titulo_do_link(href)
    return re.sub(r"\s+em$", "", linhas[0]).strip()


def _montar_anuncio(card: dict) -> dict | None:
    if not card.get("href") or not card.get("preco"):
        return None
    localizacao = _localizacao(card.get("local"))
    # só o valor "R$ 3.000" — sem "/mês", condomínio ou IPTU colados (texto sem quebra de linha)
    primeira_linha = card["preco"].split("\n")[0].strip()
    achado = re.search(r"R\$\s*[\d.]+(?:,\d{1,2})?", primeira_linha)
    preco_texto = achado.group(0) if achado else primeira_linha
    return {
        "id": _extrair_id(card["href"]),
        "site": SITE,
        "titulo": _titulo(card.get("local"), card["href"]),
        "preco": preco_texto,
        "preco_num": _numero(preco_texto),
        "localizacao": localizacao,
        "cidade": cidades.extrair(SITE, localizacao),
        "area_m2": _numero(card.get("area")),
        "quartos": str(_numero(card.get("quartos")) or ""),
        "banheiros": str(_numero(card.get("banheiros")) or ""),
        "link": card["href"].split("?")[0],
        "imagem": "",
    }


# False quando a última buscar_anuncios parou antes do fim de verdade (limite de
# páginas, erro de rede, bloqueio) — aí a lista é parcial e quem chama não deve
# concluir que o anúncio que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True


_PADRAO_TOTAL = re.compile(r"([\d.]+)\s+(?:Casas|Terrenos|Imóveis|imóveis)")


# Cards sem preço mesmo com o plano B de leitura, na busca em andamento: > 0 = lista
# parcial (a busca não pode ser dada como completa nem contar ausência).
CARDS_SEM_CONTEUDO = 0


def _ler_pagina(navegador, url: str):
    """(cards, texto da página) — uma retentativa com contexto novo se falhar/bloquear."""
    global CARDS_SEM_CONTEUDO
    for _ in range(2):
        with pagina_nova(navegador) as pg:
            try:
                pg.goto(url, timeout=25000)
                pg.wait_for_timeout(3500)
                if not bloqueado(pg):
                    cards = pg.evaluate(_JS_CARDS)
                    CARDS_SEM_CONTEUDO += sum(1 for c in cards if not c.get("preco"))
                    return cards, pg.inner_text("body")
            except Exception:
                pass
        time.sleep(5)
    return None, ""


def buscar_anuncios(
    preco_max: int, quartos_min: int, max_paginas: int = 200,
    modo: str = "aluguel", tipo_imovel: str = "casa", area_min: int = 0, area_max: int = 0,
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA, CARDS_SEM_CONTEUDO
    ULTIMA_BUSCA_COMPLETA = False
    CARDS_SEM_CONTEUDO = 0
    resultados = []
    vistos = set()
    total = None

    with abrir_navegador() as navegador:
        for pagina in range(1, max_paginas + 1):
            cards, texto = _ler_pagina(navegador, build_url(
                pagina, modo=modo, tipo_imovel=tipo_imovel, preco_max=preco_max,
                quartos_min=quartos_min, area_min=area_min, area_max=area_max))
            if cards is None:
                break  # erro/bloqueio: incompleta
            if total is None:
                m = _PADRAO_TOTAL.search(texto)
                total = int(m.group(1).replace(".", "")) if m else None
            if not cards:
                ULTIMA_BUSCA_COMPLETA = pagina > 1 and not CARDS_SEM_CONTEUDO  # página 1 vazia é suspeito, não "fim"
                break

            for card in cards:
                anuncio = _montar_anuncio(card)
                if not anuncio or anuncio["id"] in vistos:
                    continue
                vistos.add(anuncio["id"])
                if anuncio["preco_num"] and anuncio["preco_num"] > preco_max:
                    continue
                if tipo_imovel != "lote" and (_numero(anuncio["quartos"]) or 0) < quartos_min:
                    continue
                resultados.append(anuncio)

            # fim confirmado: já vimos tantos anúncios distintos quanto o site diz que existem
            if total is not None and len(vistos) >= total:
                ULTIMA_BUSCA_COMPLETA = not CARDS_SEM_CONTEUDO
                break
            time.sleep(1)

    if CARDS_SEM_CONTEUDO:
        print(f"[ZAP Imóveis] {CARDS_SEM_CONTEUDO} card(s) ficaram sem preço/conteúdo — lista parcial (ausência não conta).")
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
                    ".map(s => s.textContent).find(t => t.includes('\"Product\"'))"
                )
                if not texto:
                    return vazio
                dados = json.loads(texto)
                texto_visivel = pg.inner_text("body")
            except Exception:
                return vazio

    descricao = dados.get("description", "")
    fotos = dados.get("image", [])
    if isinstance(fotos, str):
        fotos = [fotos]
    return {"fotos": fotos, "descricao": descricao, "bloqueado": False,
            "condominio": extrair_condominio(texto_visivel)}

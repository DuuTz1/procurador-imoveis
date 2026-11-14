"""Procurador de imóveis à venda: busca casas e lotes/terrenos à venda no DF
em vários sites — mesma base do procurador/jobs/aluguel.py (aluguel), rodando os scrapers em
modo="venda" e gerando um CSV/página separados (anuncios_venda.csv /
anuncios_venda.html), pra não misturar com os resultados de aluguel.

Nem todo site tem categoria de lote/terreno própria — ver comentário de cada
scraper. OLX e QuintoAndar entram só com casa.
"""
import inspect
import os
import re
import time

from procurador.portais import dfimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import olx_scraper
from procurador.portais import quintoandar_scraper
from procurador.portais import zap_scraper
from procurador.portais import wimoveis_scraper
from procurador.portais import chavesnamao_scraper
from procurador.portais import netimoveis_scraper
from procurador.nucleo import cidades
from procurador.nucleo import config as config_mod
from procurador.nucleo.bloqueio import trava_portal, trava_scan
from procurador.nucleo.store import carregar_ids_existentes, carregar_todos, salvar_todos, salvar_um
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.filtros_venda import motivo_exclusao
from procurador.nucleo.filtros import _normalizar
from procurador.jobs.aluguel import busca_incompleta
from procurador.nucleo import caminhos

CONFIG = config_mod.carregar_venda()
PRECO_MAX = CONFIG["preco_max"]
QUARTOS_MIN = CONFIG["quartos_min"]
AREA_LOTE_MIN = CONFIG["area_lote_min"]
AREA_LOTE_MAX = CONFIG["area_lote_max"]
PRECO_MIN_LOTE = CONFIG["preco_min_lote"]

# Quantas buscas seguidas um anúncio precisa sumir da lista do site (dentro do
# mesmo tipo — casa e lote são contados separado) pra eu marcar como removido.
LIMITE_AUSENTE = 2

CAMINHO_CSV = caminhos.arquivo("anuncios_venda.csv")


# Em vários sites (visto na prática: DF Imóveis, Invicta) o campo estruturado
# do card de CASA é a área construída — o terreno, que costuma ser maior, só
# aparece mencionado no texto livre da descrição ("Terreno 900 m²", "terreno
# de esquina com 150 m²"...). Isso já confundiu quem usa a página (viu 300m²
# no card, o terreno de verdade era 900m²) — daqui pra frente, quando a
# descrição menciona o terreno, mostra os dois valores no card em vez de só
# o que o site decidiu destacar. Não afeta filtro/exclusão, só exibição.
_PADRAO_AREA_TERRENO = re.compile(r"terreno[^\d]{0,40}?(\d[\d.,]*)\s*m")


def _extrair_area_terreno(descricao: str) -> int | None:
    if not descricao:
        return None
    match = _PADRAO_AREA_TERRENO.search(_normalizar(descricao))
    if not match:
        return None
    numero = re.sub(r"[^\d]", "", match.group(1).split(",")[0])
    return int(numero) if numero else None


# Detecta se a descrição menciona aceitar financiamento — não tem campo
# estruturado pra isso em nenhum site, só texto livre (igual ao filtro de pet
# do aluguel, em procurador/nucleo/filtros.py). "financ" pega financiamento/financia/financiável/
# financiamos etc. de uma vez, sem listar cada conjugação.
_PADRAO_FINANCIAMENTO = re.compile(r"financ\w*")
# "não aceita financiamento" / "financiamento não disponível" — mesma ideia de
# olhar até 3 palavras entre "não" e o verbo do PADROES_NAO_ACEITA_ANIMAIS.
_PADRAO_NAO_ACEITA_FINANCIAMENTO = re.compile(
    r"nao\s+(\w+\s+){0,3}(aceit\w*|financi\w*)(\s+\w+){0,3}\s+financ\w*"
    r"|financ\w*(\s+\w+){0,3}\s+nao\s+(\w+\s+){0,2}(aceit\w*|dispon\w*)"
)


def _aceita_financiamento(titulo: str, descricao: str = "") -> str:
    """'1' se o título/descrição menciona aceitar financiamento, '0' se menciona
    explicitamente que NÃO aceita, '' se o texto não fala nada sobre isso
    (não dá pra saber a partir do anúncio — não conta como "não aceita").
    Olha o título também (não só a descrição) — visto na prática: lote com
    "FINANCIA" já no título do anúncio, sem repetir na descrição."""
    texto = _normalizar(f"{titulo} {descricao}")
    if not _PADRAO_FINANCIAMENTO.search(texto):
        return ""
    if _PADRAO_NAO_ACEITA_FINANCIAMENTO.search(texto):
        return "0"
    return "1"


def _filtrar_por_area(anuncios: list, tipo_imovel: str) -> list:
    """Área mín./máx. só vale pra lote/terreno (0 = sem limite naquele lado)
    — aplicado na hora de buscar, igual preço/quartos, pra não salvar o que
    já não interessa."""
    if tipo_imovel != "lote" or not (AREA_LOTE_MIN or AREA_LOTE_MAX):
        return anuncios

    resultado = []
    for a in anuncios:
        try:
            area = float(a.get("area_m2") or 0)
        except (TypeError, ValueError):
            area = 0
        if not area:
            continue
        if AREA_LOTE_MIN and area < AREA_LOTE_MIN:
            continue
        if AREA_LOTE_MAX and area > AREA_LOTE_MAX:
            continue
        resultado.append(a)
    return resultado


def _filtrar_preco_minimo_lote(anuncios: list, tipo_imovel: str) -> list:
    """Descarta lote/terreno com preço abaixo do plausível (config
    preco_min_lote) — pega de cara os anúncios de lote parcelado onde o preço
    da busca é só a parcela mensal (ex: R$ 1.599), sem precisar abrir o
    anúncio pra descobrir pela descrição (ver procurador/nucleo/filtros_venda.py, mais lento e
    nem sempre a descrição deixa claro)."""
    if tipo_imovel != "lote" or not PRECO_MIN_LOTE:
        return anuncios
    return [a for a in anuncios if a.get("preco_num") and a["preco_num"] >= PRECO_MIN_LOTE]


def salvar_novos(anuncios, ids_existentes, tipo_imovel):
    # dedup também dentro do próprio lote: a listagem às vezes repete o mesmo
    # anúncio em duas páginas (a lista anda enquanto é paginada)
    novos = list({(a["site"], a["id"]): a for a in anuncios
                  if (a["site"], a["id"]) not in ids_existentes}.values())
    for a in novos:
        a["imagens"] = [a["imagem"]] if a.get("imagem") else []
        a["tipo_imovel"] = tipo_imovel
        a["excluido"] = motivo_exclusao(a["titulo"], tipo_imovel, link=a["link"])
        a["detalhe_ok"] = ""
        salvar_um(CAMINHO_CSV, a)
    return novos


# exclusões decididas só pelo título/link do card: reavaliadas a cada busca
MOTIVOS_REAVALIAVEIS = {"", "não é casa", "anúncio de propaganda (não descreve um imóvel)"}


def atualizar_existentes(anuncios, tipo_imovel) -> dict:
    """Traz pra base o que mudou no portal em anúncio já conhecido (preço, título, quartos,
    área, link, cidade). Antes o anúncio era gravado uma vez e nunca mais atualizado: o
    preço exibido ficava defasado e, no Chaves na Mão (que põe o preço no endereço), o
    link antigo virava página vazia e a descrição nunca era lida."""
    por_chave = {(a["site"], a["id"]): a for a in anuncios}
    todos = carregar_todos(CAMINHO_CSV)
    resumo = {"precos_atualizados": 0, "outros_campos": 0, "reexibidos": 0, "ocultados": 0}
    mudou = False
    for r in todos:
        a = por_chave.get((r["site"], r["id"]))
        if not a or (r.get("tipo_imovel") or "casa") != tipo_imovel:
            continue
        try:
            novo, atual = int(float(a.get("preco_num") or 0)), int(float(r.get("preco_num") or 0))
        except (TypeError, ValueError):
            novo = atual = 0
        if novo and novo != atual:
            r["preco_num"] = str(novo)
            r["preco"] = (a.get("preco") or "").strip() or f"R$ {novo:,}".replace(",", ".")
            resumo["precos_atualizados"] += 1
            mudou = True
        for campo in ("titulo", "quartos", "area_m2", "link"):
            valor = str(a.get(campo) or "").strip()
            if valor and not valor.startswith("?") and valor != (r.get(campo) or "").strip():
                r[campo] = valor
                resumo["outros_campos"] += 1
                mudou = True
        # cidade: só se a guardada ainda é a do card (a página do anúncio às vezes corrige)
        loc = (a.get("localizacao") or "").strip()
        if (loc and loc != r.get("localizacao") and r.get("localizacao") != r.get("cidade")
                and cidades.extrair(r["site"], r.get("localizacao", "")) == r.get("cidade")):
            r["localizacao"], r["cidade"] = loc, a.get("cidade") or cidades.extrair(r["site"], loc)
            resumo["outros_campos"] += 1
            mudou = True
        if r.get("excluido", "") in MOTIVOS_REAVALIAVEIS:
            motivo = motivo_exclusao(r["titulo"], tipo_imovel, link=r["link"])
            if motivo != r.get("excluido", ""):
                if r.get("excluido") and not motivo:
                    r["detalhe_ok"] = ""  # volta a ser exibido: a descrição precisa ser (re)lida
                    resumo["reexibidos"] += 1
                elif not r.get("excluido"):
                    resumo["ocultados"] += 1
                r["excluido"] = motivo
                mudou = True
    if mudou:
        salvar_todos(CAMINHO_CSV, todos)
        site = anuncios[0]["site"] if anuncios else ""
        print(f"[{site}/{tipo_imovel}] anúncios já conhecidos: {resumo['precos_atualizados']} preço(s) atualizado(s), "
              f"{resumo['outros_campos']} outro(s) campo(s), {resumo['reexibidos']} voltaram a ser exibidos, {resumo['ocultados']} saíram.")
    return resumo


def completar_fotos(site: str, buscar_detalhe_fn, limite: int, ate: float | None = None):
    """Igual ao completar_fotos do procurador/jobs/aluguel.py (aluguel) — ver comentário lá."""
    todos = carregar_todos(CAMINHO_CSV)
    pendentes = [
        r for r in todos
        if r.get("site") == site and not r.get("excluido") and r.get("detalhe_ok") != "1"
    ]
    pendentes.sort(key=lambda r: r.get("encontrado_em", ""))

    enriquecidos = 0
    bloqueado = False
    for r in pendentes[:limite]:
        if ate and time.time() > ate:
            break  # prazo do job acabou; o resto fica pra próxima execução
        detalhe = buscar_detalhe_fn(r["link"])
        if detalhe["bloqueado"]:
            bloqueado = True
            break
        if not detalhe["fotos"] and not detalhe["descricao"]:
            # página não carregou: sem descrição não dá pra decidir financiamento nem filtros
            # de texto — fica pendente em vez de virar "0" (não aceita) pra sempre
            continue
        if detalhe["fotos"]:
            r["imagens"] = "|".join(detalhe["fotos"])
        r["cidade"] = cidades.refinar_cidade(r.get("cidade", ""), r.get("localizacao", ""), detalhe["descricao"])
        if detalhe.get("cidade") and detalhe["cidade"] != r.get("cidade"):
            r["localizacao"] = detalhe["cidade"]  # bairro do card era do anunciante, não do imóvel — descarta
            r["cidade"] = detalhe["cidade"]
        tipo_imovel = r.get("tipo_imovel") or "casa"
        if tipo_imovel == "casa":
            area_terreno = _extrair_area_terreno(detalhe["descricao"])
            if area_terreno:
                r["area_terreno_m2"] = str(area_terreno)
        # sempre grava "1" ou "0" (nunca deixa em branco) pra "" ficar reservado a
        # "ainda não verificado" — é isso que o procurador/manutencao/backfill_financiamento.py usa pra achar
        # os anúncios que tinham detalhe_ok=1 de antes desse campo existir.
        r["aceita_financiamento"] = _aceita_financiamento(r["titulo"], detalhe["descricao"]) or "0"
        r["excluido"] = motivo_exclusao(r["titulo"], tipo_imovel, link=r["link"], descricao=detalhe["descricao"])
        r["detalhe_ok"] = "1"
        enriquecidos += 1
        time.sleep(0.3)

    salvar_todos(CAMINHO_CSV, todos)

    print(f"[{site}] {enriquecidos} anúncio(s) com fotos completas agora.")
    if bloqueado:
        print(f"[{site}] o site começou a bloquear as visitas às páginas de anúncio. "
              f"Parei por aqui — {len(pendentes) - enriquecidos} anúncio(s) ainda vão "
              f"completar as fotos na próxima execução.")


def atualizar_presenca(site: str, tipo_imovel: str, ids_atuais: set, completa: bool = True,
                       confirmada: bool = False):
    """Igual ao atualizar_presenca do procurador/jobs/aluguel.py, mas escopado por tipo_imovel também
    — senão uma busca de casa marcaria todo lote do mesmo site como "sumido"
    (e vice-versa), já que cada busca só varre um tipo por vez."""
    todos = carregar_todos(CAMINHO_CSV)
    ativos = sum(1 for r in todos if r.get("site") == site and not r.get("excluido")
                 and (r.get("tipo_imovel") or "casa") == tipo_imovel)
    # busca parcial: quem apareceu continua sendo restaurado/zerado, mas quem
    # faltou não conta como ausente — a lista não diz nada sobre ele
    contar_ausencia = True
    if not completa:
        print(f"[{site}/{tipo_imovel}] busca parou antes do fim (limite de páginas/erro/bloqueio) — "
              f"não conto ausência dessa vez.")
        contar_ausencia = False
    elif not confirmada and busca_incompleta(len(ids_atuais), ativos):
        # (confirmada = o scraper conferiu o total declarado pelo site; sem isso, anúncio
        # que saiu de um site com pouco inventário nunca era removido)
        print(f"[{site}/{tipo_imovel}] busca trouxe só {len(ids_atuais)} anúncio(s) contra {ativos} ativo(s) — "
              f"parece incompleta (bloqueio/instabilidade), não conto ausência dessa vez.")
        contar_ausencia = False
    removidos_agora = 0
    for r in todos:
        if r.get("site") != site or (r.get("tipo_imovel") or "casa") != tipo_imovel:
            continue
        if r["id"] in ids_atuais:
            r["vezes_ausente"] = "0"
            if r.get("excluido") == "anúncio removido":
                # voltou a aparecer na busca — restaura em vez de ficar escondido pra sempre
                r["excluido"] = motivo_exclusao(r["titulo"], tipo_imovel, link=r["link"])
            continue
        if not contar_ausencia:
            continue
        vezes = int(r.get("vezes_ausente") or 0) + 1
        r["vezes_ausente"] = str(vezes)
        if vezes >= LIMITE_AUSENTE and not r.get("excluido"):
            r["excluido"] = "anúncio removido"
            removidos_agora += 1

    salvar_todos(CAMINHO_CSV, todos)
    if removidos_agora:
        print(f"[{site}/{tipo_imovel}] {removidos_agora} anúncio(s) marcado(s) como removido(s) "
              f"(não aparecem mais na busca do site).")


def processar_site_simples(modulo, limite_fotos: int, tipo_imovel: str = "casa", checar_presenca: bool = True):
    # OLX e DF Imóveis: um processo por vez no portal (a busca de aluguel roda em paralelo)
    with trava_portal(modulo.SITE) as livre:
        if not livre:
            print(f"[{modulo.SITE}/{tipo_imovel}] a busca de aluguel ainda está neste portal — pulo ele nesta rodada.")
            return None
        return _processar_site_simples(modulo, limite_fotos, tipo_imovel, checar_presenca)


def _processar_site_simples(modulo, limite_fotos: int, tipo_imovel: str = "casa", checar_presenca: bool = True):
    extra = {}
    if tipo_imovel == "lote" and "area_min" in inspect.signature(modulo.buscar_anuncios).parameters:
        # filtro de área na própria busca (menos páginas); _filtrar_por_area abaixo continua valendo
        extra = {"area_min": AREA_LOTE_MIN, "area_max": AREA_LOTE_MAX}
    anuncios = modulo.buscar_anuncios(
        preco_max=PRECO_MAX, quartos_min=QUARTOS_MIN, modo="venda", tipo_imovel=tipo_imovel, **extra)
    anuncios = _filtrar_por_area(anuncios, tipo_imovel)
    anuncios = _filtrar_preco_minimo_lote(anuncios, tipo_imovel)
    print(f"[{modulo.SITE}/{tipo_imovel}] {len(anuncios)} anúncios encontrados.")

    ids_existentes = carregar_ids_existentes(CAMINHO_CSV)
    novos = salvar_novos(anuncios, ids_existentes, tipo_imovel)
    atualizar_existentes(anuncios, tipo_imovel)
    if novos:
        print(f"[{modulo.SITE}/{tipo_imovel}] {len(novos)} anúncio(s) novo(s) salvos.")

    if checar_presenca:
        atualizar_presenca(modulo.SITE, tipo_imovel, {a["id"] for a in anuncios},
                           completa=getattr(modulo, "ULTIMA_BUSCA_COMPLETA", True),
                           confirmada=getattr(modulo, "ULTIMA_BUSCA_CONFIRMADA", False))

    with dfimoveis_scraper.sessao_de(modulo):
        completar_fotos(modulo.SITE, modulo.buscar_detalhe, limite=limite_fotos)


def marcar_anuncios_molde_repostados() -> int:
    """Descarta anúncios que são o mesmo "molde" repostado em vários bairros
    pra aparecer em mais buscas — visto na prática: mesma imobiliária no ZAP
    Imóveis, título genérico igual ("Lote/Terreno para comprar com 1000 m²"),
    mesmo preço e mesma área, só o bairro mudando entre um anúncio e outro
    (9 bairros diferentes pro "mesmo" lote de 1000m² a R$150mil). Exige as
    mesmas 4 colunas (site/tipo/preço/área) + MESMO título e pelo menos 3
    bairros diferentes — combinação improvável de acontecer por coincidência
    com imóveis realmente distintos. Mantém só o mais antigo do grupo."""
    todos = carregar_todos(CAMINHO_CSV)
    grupos: dict[tuple, list[dict]] = {}
    for r in todos:
        if r.get("excluido"):
            continue
        chave = (r["site"], r.get("tipo_imovel"), r.get("preco_num"), r.get("area_m2"), r["titulo"])
        grupos.setdefault(chave, []).append(r)

    marcados = 0
    for grupo in grupos.values():
        if len(grupo) < 3 or len({g["localizacao"] for g in grupo}) < 3:
            continue
        grupo.sort(key=lambda r: r.get("encontrado_em", ""))
        for r in grupo[1:]:
            r["excluido"] = "mesmo anúncio-molde repostado em vários bairros (provável spam)"
            marcados += 1

    if marcados:
        salvar_todos(CAMINHO_CSV, todos)
        print(f"{marcados} anúncio(s) descartado(s) por parecer o mesmo anúncio-molde repostado em vários bairros.")
    return marcados


def main():
    with trava_scan(esperar_seg=15 * 60, base="venda") as obtida:
        if not obtida:
            print("Já tem outro job de venda rodando agora — pulando esta execução pra não "
                  "mexer no CSV ao mesmo tempo.")
            return
        _main()


def _buscar_olx():
    # --- OLX (precisa de navegador; só casa — não tem categoria de lote confiável) ---
    with olx_scraper.abrir_navegador() as pagina_browser:
        anuncios_olx = olx_scraper.buscar_anuncios(
            pagina_browser, preco_max=PRECO_MAX, quartos_min=QUARTOS_MIN, modo="venda")
        print(f"[OLX/casa] {len(anuncios_olx)} anúncios encontrados.")

        ids_existentes = carregar_ids_existentes(CAMINHO_CSV)
        novos_olx = salvar_novos(anuncios_olx, ids_existentes, "casa")
        atualizar_existentes(anuncios_olx, "casa")
        if novos_olx:
            print(f"[OLX/casa] {len(novos_olx)} anúncio(s) novo(s) salvos.")

        atualizar_presenca(olx_scraper.SITE, "casa", {a["id"] for a in anuncios_olx},
                           completa=olx_scraper.ULTIMA_BUSCA_COMPLETA)

        completar_fotos(
            olx_scraper.SITE, lambda link: olx_scraper.buscar_detalhe(pagina_browser, link),
            limite=60,
        )


def _main():
    faixa_area = ""
    if AREA_LOTE_MIN or AREA_LOTE_MAX:
        de = f"{AREA_LOTE_MIN}m²" if AREA_LOTE_MIN else "qualquer"
        ate = f"{AREA_LOTE_MAX}m²" if AREA_LOTE_MAX else "qualquer"
        faixa_area = f", lotes de {de} até {ate}"
    piso_lote = f", lote a partir de R$ {PRECO_MIN_LOTE}" if PRECO_MIN_LOTE else ""
    print(f"Buscando imóveis à venda no DF (até R$ {PRECO_MAX}, casas com {QUARTOS_MIN}+ quartos{faixa_area}{piso_lote})...\n")

    with trava_portal(olx_scraper.SITE) as livre:
        if livre:
            _buscar_olx()
        else:
            print("[OLX/casa] a busca de aluguel ainda está no OLX — pulo o OLX nesta rodada pra não visitar junto.")

    # --- QuintoAndar: só casa (site não lista lote cru); presença pela lista completa do que está no ar
    # (buscar_anuncios só devolve ids novos, não a lista completa atual) ---
    print()
    anuncios_qa = quintoandar_scraper.buscar_anuncios(preco_max=PRECO_MAX, quartos_min=QUARTOS_MIN, modo="venda")
    print(f"[QuintoAndar/casa] {len(anuncios_qa)} anúncios encontrados.")
    ids_existentes = carregar_ids_existentes(CAMINHO_CSV)
    novos_qa = salvar_novos(anuncios_qa, ids_existentes, "casa")
    if novos_qa:
        print(f"[QuintoAndar/casa] {len(novos_qa)} anúncio(s) novo(s) salvos.")
    atualizar_presenca(quintoandar_scraper.SITE, "casa", quintoandar_scraper.ULTIMOS_IDS_NO_AR,
                       completa=quintoandar_scraper.ULTIMA_BUSCA_COMPLETA)
    completar_fotos(quintoandar_scraper.SITE, quintoandar_scraper.buscar_detalhe, limite=350)

    # --- Sites sem proteção anti-robô (ou já contornada dentro do próprio
    # scraper, caso do ZAP/WImóveis) — casa e lote/terreno onde o site suportar ---
    print()
    processar_site_simples(dfimoveis_scraper, limite_fotos=300, tipo_imovel="casa")
    print()
    processar_site_simples(dfimoveis_scraper, limite_fotos=150, tipo_imovel="lote")
    print()
    processar_site_simples(invicta_scraper, limite_fotos=50, tipo_imovel="casa")
    print()
    processar_site_simples(invicta_scraper, limite_fotos=25, tipo_imovel="lote")
    print()
    processar_site_simples(zap_scraper, limite_fotos=25, tipo_imovel="casa")
    print()
    processar_site_simples(zap_scraper, limite_fotos=25, tipo_imovel="lote")
    print()
    processar_site_simples(wimoveis_scraper, limite_fotos=25, tipo_imovel="casa")
    print()
    processar_site_simples(wimoveis_scraper, limite_fotos=25, tipo_imovel="lote")
    print()
    processar_site_simples(chavesnamao_scraper, limite_fotos=200, tipo_imovel="casa")
    print()
    processar_site_simples(chavesnamao_scraper, limite_fotos=100, tipo_imovel="lote")
    print()
    processar_site_simples(netimoveis_scraper, limite_fotos=40, tipo_imovel="casa")
    print()
    processar_site_simples(netimoveis_scraper, limite_fotos=40, tipo_imovel="lote")

    print()
    marcar_anuncios_molde_repostados()

    caminho_pagina = gerar_pagina(
        caminho_csv=CAMINHO_CSV,
        caminho_html=caminhos.arquivo("anuncios_venda.html"),
        titulo_pagina="Procurador de Imóveis à Venda",
        link_config="/configuracao_venda.html",
        link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
        mostrar_filtro_tipo=True,
        mostrar_filtro_financiamento=True,
    )
    if caminho_pagina:
        print(f"\nPágina atualizada: {caminho_pagina}")
        print("Veja em: http://localhost:8001/anuncios_venda.html")


if __name__ == "__main__":
    main()

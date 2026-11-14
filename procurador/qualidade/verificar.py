"""Harness de verificação: procura anúncios que deveriam aparecer e não aparecem
(ou o contrário) — a família de bugs que já apareceu na prática: filtro de URL
com semântica errada (OLX ros=3 = "exatamente 3"), anúncio escondido como
"removido" por uma busca incompleta, cidade classificada errado, regex de
filtro com furo, dado salvo com lógica antiga.

    ./.venv/bin/python -m procurador.qualidade.verificar                 # dados + logs (rápido, não acessa site)
    ./.venv/bin/python -m procurador.qualidade.verificar --online        # + testa cada scraper ao vivo (lento)
    ./.venv/bin/python -m procurador.qualidade.verificar --online dfimoveis invicta   # só esses sites
    ./.venv/bin/python -m procurador.qualidade.verificar --so-online zap              # só o teste ao vivo, sem dados/logs

Só lê: não grava CSV nem marca nada como visto (no QuintoAndar, chama só a
listagem de ids, não buscar_anuncios, que marca ids como vistos).
"""
import re
import csv
import inspect
import os
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime

from procurador.nucleo import cidades
from procurador.nucleo import config as config_mod
from procurador.nucleo import filtros
from procurador.nucleo import filtros_venda
from procurador.jobs.venda import _aceita_financiamento  # noqa: F401  (garante que importa sem erro)
from procurador.nucleo import caminhos

DIR = caminhos.pasta_dados()
CSV = {"aluguel": os.path.join(DIR, "anuncios.csv"), "venda": os.path.join(DIR, "anuncios_venda.csv")}
CONFIG = {"aluguel": config_mod.carregar(), "venda": config_mod.carregar_venda()}

achados: list[tuple[str, str, str, list[str]]] = []  # (gravidade, área, mensagem, exemplos)


def achado(gravidade, area, msg, exemplos=()):
    achados.append((gravidade, area, msg, [str(e) for e in list(exemplos)[:5]]))


ORDEM = {"ALTO": 0, "MÉDIO": 1, "BAIXO": 2, "INFO": 3}


def imprimir(lista):
    for grav, area, msg, exemplos in sorted(lista, key=lambda a: (ORDEM[a[0]], a[1])):
        print(f"[{grav}] {area}: {msg}")
        for e in exemplos:
            print(f"        - {e}")
    sys.stdout.flush()


def carregar(modo):
    with open(CSV[modo], newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _tipo(r):
    return r.get("tipo_imovel") or "casa"


def _ex(r):
    return f"{r['site']} {r['id']} | {r['titulo'][:50]} | {r['link']}"


# ---------------------------------------------------------------- dados salvos

def checar_dados(modo, linhas):
    ativos = [r for r in linhas if not r["excluido"]]
    cfg = CONFIG[modo]

    # duplicata de chave (site, id) — salvar_novos deveria impedir
    chaves = Counter((r["site"], r["id"]) for r in linhas)
    dup = [k for k, n in chaves.items() if n > 1]
    if dup:
        achado("MÉDIO", f"{modo}/dados", f"{len(dup)} par(es) (site, id) duplicado(s) no CSV", dup)

    # "removido" que voltou a aparecer na busca (vezes_ausente zerou) e continua escondido
    presos = [r for r in linhas if r["excluido"] == "anúncio removido" and r["vezes_ausente"] == "0"]
    if presos:
        achado("ALTO", f"{modo}/remoção",
               f"{len(presos)} anúncio(s) marcado(s) como removido(s) mas que voltaram a aparecer na busca", map(_ex, presos))

    # cidade salva diferente do que a lógica atual extrai (dado gravado com regra antiga)
    # ("Brasília" genérico não conta: aí a cidade salva pode ter vindo de algo mais específico, tipo o título)
    velhos = [r for r in linhas if cidades.extrair(r["site"], r["localizacao"]) not in ("", "Brasília", r["cidade"])]
    if velhos:
        achado("MÉDIO", f"{modo}/cidade",
               f"{len(velhos)} anúncio(s) com cidade salva diferente da que a regra atual extrai",
               (f"{_ex(r)} | salvo={r['cidade']} atual={cidades.extrair(r['site'], r['localizacao'])}" for r in velhos))

    # cidade que não vira ponto no mapa
    sem_mapa = Counter(r["cidade"] for r in ativos if not cidades.centroide(r["cidade"]))
    if sem_mapa:
        achado("BAIXO", f"{modo}/mapa", f"{sum(sem_mapa.values())} anúncio(s) ativo(s) com cidade sem coordenada (não aparecem no mapa)",
               (f"{c!r}: {n}" for c, n in sem_mapa.most_common()))

    # muito anúncio caindo no genérico "Brasília" num site = extração provavelmente falhando
    por_site = defaultdict(Counter)
    for r in ativos:
        por_site[r["site"]][r["cidade"]] += 1
    for site, c in por_site.items():
        total = sum(c.values())
        if total >= 15 and c["Brasília"] / total > 0.5:
            achado("MÉDIO", f"{modo}/cidade",
                   f"{site}: {c['Brasília']}/{total} ativos caem em 'Brasília' genérico (RA não reconhecida?)",
                   (_ex(r) + " | " + r["localizacao"] for r in ativos if r["site"] == site and r["cidade"] == "Brasília"))

    # filtro de título/link/cidade: o que a regra ATUAL diria, comparado ao salvo
    def motivo_atual(r):
        if modo == "aluguel":
            return filtros.motivo_exclusao(r["titulo"], link=r["link"], cidade=r["cidade"],
                                           exigir_imovel_inteiro=cfg["exigir_imovel_inteiro"],
                                           exigir_aceita_pet=cfg["exigir_aceita_pet"])
        return filtros_venda.motivo_exclusao(r["titulo"], _tipo(r), link=r["link"])

    deveriam_sair = [(r, m) for r in ativos if (m := motivo_atual(r))]
    if deveriam_sair:
        achado("MÉDIO", f"{modo}/filtro", f"{len(deveriam_sair)} anúncio(s) ativo(s) que a regra atual descartaria só pelo título/cidade",
               (f"{_ex(r)} | {m}" for r, m in deveriam_sair))
    so_titulo = {"não é casa", "cidade fora do que interessa", "anúncio de propaganda (não descreve um imóvel)"}
    escondidos_velhos = [r for r in linhas if r["excluido"] in so_titulo and not motivo_atual(r)]
    if escondidos_velhos:
        achado("ALTO", f"{modo}/filtro", f"{len(escondidos_velhos)} anúncio(s) descartado(s) por motivo que a regra atual não confirma mais",
               (f"{_ex(r)} | salvo: {r['excluido']}" for r in escondidos_velhos))

    # vazamento dos limites da configuração
    vaz = [r for r in ativos if r["preco_num"] and float(r["preco_num"]) > cfg["preco_max"]]
    if vaz:
        achado("BAIXO", f"{modo}/config", f"{len(vaz)} ativo(s) acima do preço máximo ({cfg['preco_max']}) — salvos antes de baixar o limite?",
               (f"{_ex(r)} | {r['preco']}" for r in vaz))
    vaz = [r for r in ativos if _tipo(r) == "casa" and r["quartos"].isdigit() and int(r["quartos"]) < cfg["quartos_min"]]
    if vaz:
        achado("BAIXO", f"{modo}/config", f"{len(vaz)} ativo(s) com menos quartos que o mínimo ({cfg['quartos_min']})",
               (f"{_ex(r)} | {r['quartos']} qts" for r in vaz))

    # distribuição por site: sinal de filtro escondido na URL (o caso do OLX ros=3)
    casas = defaultdict(list)
    for r in linhas:
        if _tipo(r) == "casa":
            casas[r["site"]].append(r)
    for site, rs in casas.items():
        qts = Counter(r["quartos"] for r in rs if r["quartos"])
        if len(rs) >= 20 and len(qts) == 1:
            achado("ALTO", f"{modo}/busca", f"{site}: todos os {len(rs)} anúncios salvos têm {next(iter(qts))} quartos — filtro de URL cortando o resto?")
        precos = [float(r["preco_num"]) for r in rs if r["preco_num"]]
        if len(precos) >= 20 and max(precos) < 0.7 * cfg["preco_max"]:
            achado("MÉDIO", f"{modo}/busca", f"{site}: maior preço já salvo é {max(precos):.0f}, bem abaixo do limite {cfg['preco_max']} — teto escondido na busca?")

    if modo == "aluguel":
        from procurador.nucleo import condominio as cond_mod
        sem_cond = [r for r in ativos if not cond_mod.custo_total_confirmado(r)]
        if sem_cond:
            estados = Counter(cond_mod.status_condominio(r) for r in sem_cond)
            achado("MÉDIO", "aluguel/condomínio",
                   f"{len(sem_cond)} ativo(s) com custo total não confirmado ({dict(estados)}) — o preço mostrado é só o aluguel; "
                   "aparecem na página como 'custo total pendente' (procurador/manutencao/backfill_condominio.py respeita a política de rechecagem)",
                   (f"{s}: {n}" for s, n in Counter(r["site"] for r in sem_cond).most_common()))
        incoerentes = [r for r in ativos if r.get("condominio_status") == "CONFIRMADO" and not r.get("condominio")]
        if incoerentes:
            achado("ALTO", "aluguel/condomínio", f"{len(incoerentes)} ativo(s) com status CONFIRMADO mas sem valor de condomínio")

    # backlog de descrição pendente (filtros de texto ainda não aplicados)
    pend = [r for r in ativos if r["detalhe_ok"] != "1"]
    if pend:
        mais_velho = min(r["encontrado_em"] for r in pend)
        achado("BAIXO", f"{modo}/backlog", f"{len(pend)} ativo(s) ainda sem descrição checada (mais antigo: {mais_velho})",
               (f"{s}: {n}" for s, n in Counter(r["site"] for r in pend).most_common()))

    if modo == "venda":
        sem_fin = [r for r in ativos if r["detalhe_ok"] == "1" and not r.get("aceita_financiamento")]
        if sem_fin:
            achado("BAIXO", "venda/financiamento", f"{len(sem_fin)} ativo(s) com descrição checada mas sem a marcação de financiamento (rodar procurador/manutencao/backfill_financiamento.py)",
                   (f"{s}: {n}" for s, n in Counter(r["site"] for r in sem_fin).most_common()))


# ---------------------------------------------------------------------- logs

RECENTES = 3  # nº de execuções finais que contam como "situação atual" de uma busca


def classificar_buscas(entradas):
    """entradas: {chave: [(quando, n_encontrados, incompleta), ...]} em ordem cronológica.

    `incompleta` = o próprio scraper/pipeline marcou aquela busca como parcial ("busca parou
    antes do fim", "parece incompleta"): nesse caso nenhum anúncio foi dado como removido,
    então um 0 assim é uma falha PROTEGIDA, não perda de dados. Devolve
    [(gravidade, mensagem, exemplos)].

    - qualquer 0 nas últimas RECENTES execuções, ou 0 em todas -> ALTO (risco atual);
    - 0 antigo SEM marcação de incompleta (falha silenciosa) -> MÉDIO;
    - 0 antigo COM marcação de incompleta (protegido) -> BAIXO, com as datas listadas."""
    saida = []
    for chave, ex in sorted(entradas.items()):
        if len(ex) < 5 or "QuintoAndar" in chave:
            continue  # QuintoAndar devolve só ids novos: 0 é normal
        ns = [n for _, n, _ in ex]
        media = sum(ns) / len(ns)
        zeros = [(q, inc) for q, n, inc in ex if n == 0]
        recentes_zero = [q for q, n, _ in ex[-RECENTES:] if n == 0]
        datas = [f"{q} {'(busca marcada incompleta)' if inc else '(SEM marcação de incompleta)'}" for q, inc in zeros]
        if media == 0:
            saida.append(("ALTO", f"logs/busca: {chave}: 0 resultados em todas as {len(ns)} execuções — scraper quebrado ou categoria vazia", datas[-8:]))
        elif recentes_zero:
            saida.append(("ALTO", f"logs/busca: {chave}: 0 resultados em {len(recentes_zero)} das últimas {RECENTES} execuções — falha em andamento", datas[-5:]))
        elif zeros:
            silenciosos = [q for q, inc in zeros if not inc]
            if silenciosos:
                saida.append(("MÉDIO", f"logs/busca: {chave}: {len(silenciosos)} execução(ões) antigas com 0 resultados SEM marcação de busca incompleta "
                              f"(falha silenciosa; as {RECENTES} últimas execuções estão normais, média {media:.0f})", datas[-5:]))
            else:
                saida.append(("BAIXO", f"logs/busca: {chave}: {len(zeros)} execução(ões) antigas com 0 resultados, todas marcadas como busca incompleta "
                              f"(nenhum anúncio foi dado como removido; as {RECENTES} últimas execuções estão normais, média {media:.0f})", datas[-5:]))
        elif min(ns) < 0.5 * media:
            completas = [n for _, n, inc in ex if not inc]
            if completas and min(completas) >= 0.5 * (sum(completas) / len(completas)):
                baixas = [q for q, n, _ in ex if n < 0.5 * media]
                saida.append(("BAIXO", f"logs/busca: {chave}: resultado caiu a {min(ns)} (média {media:.0f}) só em execução(ões) marcadas como busca incompleta "
                              "(ausência não contada); as completas estão estáveis", baixas[-5:]))
            else:
                saida.append(("MÉDIO", f"logs/busca: {chave}: resultado oscila de {min(ns)} a {max(ns)} (média {media:.0f}) mesmo entre buscas completas — pode contar como 'sumiu'", ()))
    return saida


def _ler_buscas_do_journal(saida, entradas):
    ultima = {}
    for linha in saida.splitlines():
        partes = linha.split(" ", 2)
        quando, texto = (partes[0][:16].replace("T", " "), partes[2] if len(partes) > 2 else "") if partes[0][:2] == "20" else ("", linha)
        texto = texto.split("]: ", 1)[-1] if "python[" in texto.split(" ", 1)[0] or re.match(r"\S+ \S*python\S*\[\d+\]: ", texto) else texto
        texto = texto.strip()
        if not texto.startswith("["):
            continue
        chave = texto[1:texto.index("]")] if "]" in texto else ""
        if "/" not in chave:
            chave += "/aluguel"
        resto = texto[texto.index("]") + 2:] if "]" in texto else ""
        if "anúncios encontrados" in resto:
            entradas[chave].append([quando, int(resto.split()[0]), False])
            ultima[chave] = entradas[chave][-1]
        elif ("busca parou antes do fim" in resto or "parece incompleta" in resto) and chave in ultima:
            ultima[chave][2] = True


def checar_logs(dias=14):
    entradas = defaultdict(list)
    erros = Counter()
    for unidade in ("scan", "venda-scan", "olx-completar"):
        try:
            saida = subprocess.run(
                ["journalctl", "--user", "-u", f"procurador-imoveis-{unidade}.service",
                 "--since", f"{dias} days ago", "--no-pager", "-o", "short-iso"],
                capture_output=True, text=True, timeout=60).stdout
        except Exception as e:
            achado("BAIXO", "logs", f"não consegui ler o journal de {unidade}: {e}")
            continue
        _ler_buscas_do_journal(saida, entradas)
        for linha in saida.splitlines():
            if "Traceback" in linha or "Error:" in linha:
                erros[f"{unidade}: {linha.split(']: ', 1)[-1].strip()[:120]}"] += 1

    for gravidade, msg, exemplos in classificar_buscas({k: [tuple(e) for e in v] for k, v in entradas.items()}):
        area, _, resto = msg.partition(": ")
        achado(gravidade, area, resto, exemplos)
    for msg, n in erros.most_common(10):
        achado("MÉDIO", "logs/erros", f"{n}x {msg}")


# --------------------------------------------------------------- regressão de filtros

CASOS_FILTRO_ALUGUEL = [
    # (título, descrição, deve excluir?)  — casos reais que já escaparam
    ("ÓTIMA CASA COM 03 QUARTOS, 1º ANDAR", "*SOMENTE A PARTE DO 1° ANDAR, COM ENTRADA INDEPENDENTE*", True),
    # título de chamada comercial = molde de intermediário, não é um imóvel
    ("Compre sua casa parcellada", "", True),
    ("Saia do aluguel(parcello)", "", True),
    ("Compre sua casa de forma pratica !!!!", "", True),
    ("REALIZE O SONHO DA CASA PRÓPRIA EM CEILÂNDIA SUL", "", True),
    ("Chega de sonhar com a casa própria. Comece a procurar a sua!", "", True),
    # imóvel de verdade que só cita parcelamento/sonho: tem que continuar
    ("Vendo casa no P Sul (parcelado)", "", False),
    ("Casa 3 quartos, realize o sonho da casa própria", "", False),
    # "localizado na parte superior" só vale se o sujeito for o imóvel (DF Imóveis 1449732)
    ("ALUGA CASA 3 QUARTOS COM AREA GOURMET", "Área gourmet localizada na parte superior da casa.", False),
    ("Casa", "Imóvel localizado no andar superior, com 85m2.", True),
    ("Casa", "Não aceito pet.", True),
    ("Casa", "Não será permitido animais.", True),
    ("Casa", "Alugo parte de cima de um sobrado", True),
    ("Casa", "Casa nos fundos do lote, entrada independente", True),
    ("CASA 3 QUARTOS RIACHO FUNDO 1", "Sala, 3 quartos, 2 banheiros. 1 vaga na garagem  Obs: Não é sozinha no lote + Informações", True),
    ("Casa", "Casa 3 quartos. Não é sozinho no lote.", True),
    ("Casa", "Casa 3 quartos, sozinha no lote, com quintal.", False),
    ("Casa", "Casa independente, é sozinha no lote.", False),
    ("Apartamento 3 quartos", "", True),
    ("Casa completa", "Suítes no pavimento superior e sala no térreo.", False),
    ("Casa", "Cuidado com animais peçonhentos na região.", False),
    ("Sobrado", "Cozinha integrada na parte superior.", False),
    ("Casa 3 quartos", "Aceita pet. Quintal grande.", False),
]
CASOS_FINANCIAMENTO = [
    ("LOTE 1000M² ... FINANCIA TROCA", "", "1"),
    ("Casa", "Aceita financiamento bancário e FGTS.", "1"),
    ("Casa", "Não aceita financiamento, somente à vista.", "0"),
    ("Casa", "Casa com piscina.", ""),
]
CASOS_CIDADE = [
    ("DF Imóveis", "Condomínio Belvedere Green, JARDIM BOTANICO, BRASILIA", "Jardim Botânico"),
    ("DF Imóveis", "QC 6, JARDINS MANGUEIRAL, BRASILIA", "Jardim Botânico"),
    ("QuintoAndar", "Brasília, Ceilândia Norte (ceilândia)", "Ceilândia"),
    ("OLX", "Brasília, Taguatinga Sul", "Taguatinga"),
    ("OLX", "Valparaíso de Goiás, Centro", "Valparaíso de Goiás"),
    ("WImóveis", "Distrito Federal, Jardim Botânico", "Jardim Botânico"),
    ("Invicta Imóveis", "Sul, Águas Claras", "Águas Claras"),
    ("ZAP Imóveis", "Brasília, Ponte Alta Norte", "Gama"),
]


def checar_regressao():
    from procurador.jobs.venda import _aceita_financiamento
    from procurador.portais import olx_scraper
    for titulo, desc, excluir in CASOS_FILTRO_ALUGUEL:
        m = filtros.motivo_exclusao(titulo, desc)
        if bool(m) != excluir:
            achado("ALTO", "regressão/filtro", f"esperado {'excluir' if excluir else 'manter'}, deu {m!r}: {titulo} | {desc}")
    for titulo, desc, esperado in CASOS_FINANCIAMENTO:
        if (r := _aceita_financiamento(titulo, desc)) != esperado:
            achado("ALTO", "regressão/financiamento", f"esperado {esperado!r}, deu {r!r}: {titulo} | {desc}")
    for site, loc, esperado in CASOS_CIDADE:
        if (r := cidades.extrair(site, loc)) != esperado:
            achado("ALTO", "regressão/cidade", f"esperado {esperado!r}, deu {r!r}: {site} | {loc}")
    checar_regressao_presenca()
    checar_regressao_integridade()
    checar_regressao_condominio()
    checar_regressao_cobertura()
    url = olx_scraper.build_url(3800, 3, 1)
    if not all(f"ros={n}" in url for n in (3, 4, 5)):
        achado("ALTO", "regressão/olx", f"URL do OLX não pede 3, 4 e 5+ quartos: {url}")
    # URLs de busca: cada regra aqui foi descoberta testando contra o total que o site
    # informa — se mudar sem querer, anúncios somem da busca sem nenhum erro aparecer.
    from procurador.portais import chavesnamao_scraper
    from procurador.portais import dfimoveis_scraper
    from procurador.portais import wimoveis_scraper
    from procurador.portais import zap_scraper
    checagens = [
        ("dfimoveis", dfimoveis_scraper.build_url(2, "venda", "casa", preco_max=900000, quartos=5),
         ["pagina=2", "valorfinal=900000", "quartos=5"]),
        ("zap", zap_scraper.build_url(2, "aluguel", "casa", preco_max=3800, quartos_min=3),
         ["pagina=2", "precoMaximo=", "quartos=3,4"]),
        ("zap/lote", zap_scraper.build_url(1, "venda", "lote", preco_max=900000, area_min=400, area_max=1000),
         ["areaMinima=400", "areaMaxima=1000"]),
        ("wimoveis", wimoveis_scraper.build_url(2, "aluguel", "casa", preco_max=3800, quartos_min=3),
         ["/mais-de-3-quartos", "page=2", "price=,"]),
    ]
    for nome, url, partes in checagens:
        faltando = [x for x in partes if x not in url]
        if faltando:
            achado("ALTO", f"regressão/url-{nome}", f"URL de busca sem {faltando}: {url}")
    if "pagina=" in wimoveis_scraper.build_url(2, "aluguel", "casa"):
        achado("ALTO", "regressão/url-wimoveis", "WImóveis voltou a usar ?pagina= (o site ignora; use page=)")
    if dfimoveis_scraper.MARGEM_PRECO_URL < 1.2:
        achado("MÉDIO", "regressão/url-dfimoveis", "teto de preço da URL sem folga — o site indexa preço diferente do card")
    from procurador.nucleo.condominio import aplicar_total, extrair_condominio
    for texto, esperado in [("Aluguel R$ 3.800 Condomínio R$ 600", 600), ("Condomínio: R$ 0 - IPTU: R$ 41", 0),
                            ("Condomínio Não informado", None), ("casa em condomínio fechado R$ 3.500", None)]:
        if extrair_condominio(texto) != esperado:
            achado("ALTO", "regressão/condomínio", f"{texto!r}: esperado {esperado}, deu {extrair_condominio(texto)}")
    reg = {"preco": "R$ 3.800", "preco_num": "3800"}
    aplicar_total(reg, 600)
    aplicar_total(reg, 600)
    if reg["preco_num"] != "4400":
        achado("ALTO", "regressão/condomínio", f"total deveria ser 4400 (sem somar duas vezes), deu {reg['preco_num']}")
    from procurador.portais import quintoandar_scraper
    if "CasaCondominio" not in quintoandar_scraper.TIPOS_CASA:
        achado("ALTO", "regressão/quintoandar", "casa em condomínio (CasaCondominio) voltou a ser descartada")
    if "--" in chavesnamao_scraper.link_canonico("https://x/casa-aguas-claras--RS3500/id-1/"):
        achado("ALTO", "regressão/chaves", "link do Chaves na Mão com hífen duplo (servidor devolve página vazia)")


def checar_regressao_presenca():
    """Lógica de "anúncio removido" num CSV temporário — não toca nos dados reais."""
    import contextlib
    import io
    import tempfile
    from procurador.jobs import aluguel as main
    from procurador.nucleo import store
    with tempfile.TemporaryDirectory() as tmp:
        caminho = os.path.join(tmp, "p.csv")
        original = main.CAMINHO_CSV
        main.CAMINHO_CSV = caminho

        def cenario(ids, completa=True, vezes=1):
            linhas = [dict(id=str(i), site="X", titulo="Casa", link="l", cidade="Gama", excluido="", vezes_ausente="0")
                      for i in range(10)]
            linhas[9].update(excluido="anúncio removido", vezes_ausente="3")
            store.salvar_todos(caminho, linhas)
            with contextlib.redirect_stdout(io.StringIO()):
                for _ in range(vezes):
                    main.atualizar_presenca("X", set(ids), completa=completa)
            return {r["id"]: (r["excluido"], r["vezes_ausente"]) for r in store.carregar_todos(caminho)}
        try:
            casos = [
                ("removido que volta à busca é restaurado", cenario([str(i) for i in range(8)] + ["9"])["9"] == ("", "0")),
                ("busca parcial não conta ausência", cenario(["0", "9"], completa=False)["5"] == ("", "0")),
                ("busca parcial ainda restaura quem apareceu", cenario(["0", "9"], completa=False)["9"] == ("", "0")),
                ("busca vazia não conta ausência", cenario([])["5"] == ("", "0")),
                ("menos da metade dos ativos não conta ausência", cenario(["0", "1"])["5"] == ("", "0")),
                ("2 buscas completas sem o anúncio marcam removido", cenario([str(i) for i in range(8)], vezes=2)["8"][0] == "anúncio removido"),
            ]
        finally:
            main.CAMINHO_CSV = original
    for nome, ok in casos:
        if not ok:
            achado("ALTO", "regressão/presença", f"falhou: {nome}")


def checar_regressao_integridade():
    """Persistência atômica, fila de re-checagem após restauração, estados da busca,
    registro de execuções e CSV -> HTML — tudo em diretório temporário."""
    import contextlib
    import csv as csv_mod
    import io
    import tempfile
    from procurador.nucleo import execucoes
    from procurador.web import gerar_pagina
    from procurador.jobs import aluguel as main
    from procurador.nucleo import store
    from procurador.qualidade import auditar
    with tempfile.TemporaryDirectory() as tmp:
        caminho = os.path.join(tmp, "i.csv")
        base = lambda i, **k: {**dict(id=str(i), site="X", titulo="Casa", link=f"l{i}", cidade="Gama", localizacao="Gama",
                                      preco="R$ 1.000", preco_num="1000", quartos="3", banheiros="1", area_m2="100",
                                      excluido="", vezes_ausente="0", detalhe_ok="1"), **k}
        # 1) escrita interrompida não corrompe o CSV anterior
        store.salvar_todos(caminho, [base(1), base(2)])
        antes = open(caminho, encoding="utf-8").read()
        original_writerow = csv_mod.DictWriter.writerow
        def quebra(self, row):
            if row.get("id") == "2":
                raise OSError("disco cheio (simulado)")
            return original_writerow(self, row)
        csv_mod.DictWriter.writerow = quebra
        try:
            try:
                store.salvar_todos(caminho, [base(1), base(2), base(3)])
            except OSError:
                pass
        finally:
            csv_mod.DictWriter.writerow = original_writerow
        if open(caminho, encoding="utf-8").read() != antes:
            achado("ALTO", "regressão/persistência", "escrita interrompida corrompeu o CSV anterior")
        if os.path.exists(caminho + ".tmp"):
            achado("MÉDIO", "regressão/persistência", "escrita interrompida deixou .tmp pra trás")

        # 2) anúncio restaurado volta pra fila de checagem da descrição
        original = main.CAMINHO_CSV
        main.CAMINHO_CSV = caminho
        try:
            store.salvar_todos(caminho, [base(1, excluido="anúncio removido")])
            with contextlib.redirect_stdout(io.StringIO()):
                r = main.atualizar_presenca("X", {"1"}, completa=True)
            linha = store.carregar_todos(caminho)[0]
            if linha["excluido"] != "" or linha["detalhe_ok"] != "":
                achado("ALTO", "regressão/presença", "restaurado não voltou pra fila de checagem da descrição (detalhe_ok deveria ser vazio)")
            if r.get("restaurados") != 1:
                achado("MÉDIO", "regressão/presença", f"contador de restaurados errado: {r}")
            # 3) estados da busca
            store.salvar_todos(caminho, [base(i) for i in range(10)])
            with contextlib.redirect_stdout(io.StringIO()):
                est = {
                    "incompleta": main.atualizar_presenca("X", {"0"}, completa=False)["estado"],
                    "suspeita": main.atualizar_presenca("X", set(), completa=True)["estado"],
                    "concluida": main.atualizar_presenca("X", {str(i) for i in range(10)}, completa=True)["estado"],
                }
            for esperado, obtido in est.items():
                if esperado != obtido:
                    achado("ALTO", "regressão/presença", f"estado da busca: esperado {esperado}, deu {obtido}")
        finally:
            main.CAMINHO_CSV = original

        # 3b) página de detalhe que não carregou NÃO conta como checada (aluguel e venda)
        from procurador.jobs import venda as main_venda
        vazio = {"fotos": [], "descricao": "", "bloqueado": False}
        bom = {"fotos": ["f"], "descricao": "Casa boa. Aceita pet.", "bloqueado": False, "condominio": 300}
        for rotulo, mod in (("aluguel", main), ("venda", main_venda)):
            original = mod.CAMINHO_CSV
            mod.CAMINHO_CSV = caminho
            try:
                for detalhe, esperado in ((vazio, ""), (bom, "1")):
                    store.salvar_todos(caminho, [base(1, detalhe_ok="")])
                    with contextlib.redirect_stdout(io.StringIO()):
                        mod.completar_fotos("X", lambda link, d=detalhe: dict(d), 5)
                    obtido = store.carregar_todos(caminho)[0]["detalhe_ok"]
                    if obtido != esperado:
                        achado("ALTO", "regressão/detalhe",
                               f"{rotulo}: detalhe {'vazio' if detalhe is vazio else 'ok'} → detalhe_ok={obtido!r}, esperado {esperado!r}")
            finally:
                mod.CAMINHO_CSV = original
        store.salvar_todos(caminho, [base(1, detalhe_ok="")])
        main.CAMINHO_CSV = caminho
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                main.completar_fotos("X", lambda link: dict(bom), 5)
            lin = store.carregar_todos(caminho)[0]
            if (lin["condominio"], lin["preco_num"]) != ("300", "1300"):
                achado("ALTO", "regressão/condomínio", f"aluguel+condomínio: esperado 300/1300, deu {lin['condominio']}/{lin['preco_num']}")
            store.salvar_todos(caminho, [base(2, detalhe_ok="")])
            with contextlib.redirect_stdout(io.StringIO()):
                main.completar_fotos("X", lambda link: {**bom, "condominio": None}, 5)
            lin = store.carregar_todos(caminho)[0]
            if (lin["condominio"], lin["preco_num"]) != ("", "1000"):
                achado("ALTO", "regressão/condomínio", f"sem condomínio no texto: esperado vazio/1000 (não confirmado), deu {lin['condominio']}/{lin['preco_num']}")
        finally:
            main.CAMINHO_CSV = original

        # 4) registro de execuções: ida e volta
        antigo = execucoes.CAMINHO
        execucoes.CAMINHO = os.path.join(tmp, "e.jsonl")
        try:
            execucoes.registrar("aluguel", "X", estado="concluida", encontrados=3)
            regs = execucoes.carregar(execucoes.CAMINHO)
            if not (len(regs) == 1 and regs[0]["encontrados"] == 3 and regs[0]["run_id"]):
                achado("ALTO", "regressão/execuções", f"registro de execução não fez a ida e volta: {regs}")
        finally:
            execucoes.CAMINHO = antigo

        # 5) CSV -> HTML: todo elegível aparece, descartado não aparece
        csv_ = os.path.join(tmp, "g.csv")
        html_ = os.path.join(tmp, "g.html")
        store.salvar_todos(csv_, [base(1), base(2, excluido="não aceita animais"), base(3, excluido="anúncio removido"), base(4)])
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=html_)
        no_html = auditar.ids_no_html(html_)
        if no_html != {"X:1", "X:4"}:
            achado("ALTO", "regressão/html", f"CSV->HTML: esperado {{X:1, X:4}}, página tem {no_html}")


# -------------------------------------------------------------------- ao vivo

def checar_regressao_condominio():
    """Estados do condomínio (CONFIRMADO / NAO_INFORMADO / FALHA_EXTRACAO / BLOQUEADO /
    PENDENTE), política de rechecagem, filtro de preço e CSV antigo -> página."""
    import contextlib
    import io
    import json as json_mod
    import re
    import tempfile
    from datetime import timedelta
    from procurador.nucleo import condominio as c
    from procurador.web import gerar_pagina
    from procurador.nucleo import store

    def falha(msg):
        achado("ALTO", "regressão/condomínio-estados", msg)

    t0 = datetime(2026, 1, 1, 12, 0)
    novo = lambda **k: {"site": "X", "preco_num": "3000", "preco": "R$ 3.000", "condominio": "", **k}
    pagina = {"fotos": ["f"], "descricao": "Casa boa", "bloqueado": False}

    # 1) um caso por estado; só CONFIRMADO grava número
    r = novo()
    if c.registrar_tentativa(r, {**pagina, "condominio": 300}, agora=t0) != c.CONFIRMADO or (r["condominio"], r["preco_num"]) != ("300", "3300"):
        falha(f"CONFIRMADO: esperado 300/3300, deu {r['condominio']}/{r['preco_num']}")
    r = novo()
    if c.registrar_tentativa(r, {**pagina, "condominio": 0}, agora=t0) != c.CONFIRMADO or r["condominio"] != "0":
        falha("R$ 0 explícito deveria ser CONFIRMADO com condomínio 0")
    casos = {
        c.NAO_INFORMADO: lambda r: c.registrar_tentativa(r, {**pagina, "condominio": None}, agora=t0),
        c.FALHA_EXTRACAO: lambda r: c.registrar_tentativa(r, {"fotos": [], "descricao": "", "bloqueado": False}, agora=t0),
        c.BLOQUEADO: lambda r: c.registrar_tentativa(r, {"fotos": [], "descricao": "", "bloqueado": True}, agora=t0),
    }
    for esperado, f in casos.items():
        r = novo()
        if (got := f(r)) != esperado or c.status_condominio(r) != esperado:
            falha(f"esperado {esperado}, deu {got}")
        if (r["condominio"], r["preco_num"], r["preco"]) != ("", "3000", "R$ 3.000"):
            falha(f"{esperado} alterou condomínio/preço (virou zero?): {r['condominio']!r}/{r['preco_num']}")
    r = novo()
    if c.registrar_tentativa(r, erro=True, agora=t0) != c.FALHA_EXTRACAO or r["condominio"] != "":
        falha("exceção na visita deveria ser FALHA_EXTRACAO sem condomínio")
    if c.status_condominio(novo()) != c.PENDENTE or c.status_condominio(novo(condominio="450")) != c.CONFIRMADO:
        falha("linha de CSV antigo: vazio deveria ser PENDENTE e preenchido CONFIRMADO")
    if c.status_condominio(novo(condominio_status="CONFIRMADO")) != c.PENDENTE:
        falha("status CONFIRMADO sem valor de condomínio deveria contar como PENDENTE")
    r = novo(condominio="300", preco_aluguel="3000", preco_num="3300", condominio_status="CONFIRMADO")
    c.registrar_tentativa(r, erro=True, agora=t0)
    c.registrar_tentativa(r, {**pagina, "condominio": None}, agora=t0)
    c.registrar_tentativa(r, {"fotos": [], "descricao": "", "bloqueado": True}, agora=t0)
    if (r["condominio"], r["preco_num"], c.status_condominio(r)) != ("300", "3300", c.CONFIRMADO):
        falha("falha posterior sobrescreveu um condomínio já confirmado")

    # 2) política de rechecagem
    r = novo(); c.registrar_tentativa(r, {**pagina, "condominio": None}, agora=t0)
    if c.deve_tentar(r, t0 + timedelta(days=13)) or not c.deve_tentar(r, t0 + timedelta(days=15)):
        falha("NAO_INFORMADO deve esperar 14 dias para ser rechecado")
    r = novo(); esperas = []
    for i in range(c.MAX_TENTATIVAS_FALHA):
        c.registrar_tentativa(r, erro=True, agora=t0)
        esperas.append(datetime.strptime(r["condominio_proxima"], "%Y-%m-%d %H:%M") - t0)
    if esperas[:4] != list(c.BACKOFF_FALHA) or esperas[-1] != c.ESPERA_FALHA_ESGOTADA or esperas != sorted(esperas):
        falha(f"backoff das falhas fora do esperado: {esperas}")
    if c.deve_tentar(r, t0 + timedelta(days=6)) or not c.deve_tentar(r, t0 + timedelta(days=8)):
        falha("falhas esgotadas devem esperar 7 dias")
    r = novo(site="OLX"); c.registrar_tentativa(r, {"fotos": [], "descricao": "", "bloqueado": True}, agora=t0)
    outro = novo(site="OLX")
    if not c.site_em_espera([r, outro], "OLX", t0 + timedelta(hours=5)) or c.site_em_espera([r, outro], "OLX", t0 + timedelta(hours=7)):
        falha("fonte bloqueada deve ficar 6 h em espera")
    if c.site_em_espera([r, outro], "ZAP Imóveis", t0):
        falha("bloqueio de uma fonte não pode travar as outras")

    # 3) filtro de preço (teto 3.800): confirmado dentro / pendente / acima
    teto = 3800
    excl = lambda pn: filtros.motivo_exclusao("Casa 3 quartos", cidade="Gama", preco_num=pn, preco_max=teto)
    if excl(3800) or not excl(3801):
        falha("teto de R$ 3.800: 3.800 passa, 3.801 não")
    total = novo(preco_aluguel="3500", condominio="400", preco_num="3900", condominio_status="CONFIRMADO")
    if not excl(float(total["preco_num"])):
        falha("aluguel 3.500 + condomínio 400 confirmado deveria passar do teto")
    if excl(3500):
        falha("aluguel 3.500 com condomínio desconhecido não pode ser descartado automaticamente")
    if not excl(3900):
        falha("aluguel sozinho já acima do teto deve ser descartado")

    # 4) CSV antigo (sem as colunas novas) -> página com categoria de custo pendente
    with tempfile.TemporaryDirectory() as tmp:
        antigo = os.path.join(tmp, "a.csv")
        cab = [x for x in store.CAMPOS if x not in ("condominio_tentativas", "condominio_proxima")]  # cabeçalho parcialmente antigo
        base = dict(site="X", titulo="Casa", cidade="Gama", localizacao="Gama", quartos="3", banheiros="1",
                    area_m2="100", excluido="", vezes_ausente="0", detalhe_ok="1", imagens="", tipo_imovel="casa")
        linhas = [
            {**base, "id": "1", "link": "l1", "preco": "R$ 3.300", "preco_num": "3300", "condominio": "300", "preco_aluguel": "3000"},
            {**base, "id": "2", "link": "l2", "preco": "R$ 3.000", "preco_num": "3000"},
            {**base, "id": "3", "link": "l3", "site": "QuintoAndar", "preco": "R$ 3.500", "preco_num": "3500"},
            {**base, "id": "4", "link": "l4", "preco": "R$ 3.100", "preco_num": "3100", "condominio_status": "FALHA_EXTRACAO"},
        ]
        import csv as csv_mod
        with open(antigo, "w", newline="", encoding="utf-8") as f:
            w = csv_mod.DictWriter(f, fieldnames=cab, extrasaction="ignore", restval="")
            w.writeheader(); w.writerows(linhas)
        lidas = store.carregar_todos(antigo)
        if any(campo not in lidas[0] for campo in store.CAMPOS):
            falha("CSV antigo lido sem as colunas novas")
        store.salvar_um(antigo, {**base, "id": "5", "link": "l5", "preco": "R$ 2.000", "preco_num": "2000", "imagens": []})
        lidas = store.carregar_todos(antigo)
        if len(lidas) != 5 or lidas[4]["id"] != "5" or lidas[4]["preco_num"] != "2000" or lidas[0]["condominio"] != "300":
            falha("anexar a um CSV com cabeçalho antigo desalinhou as colunas")
        saida = os.path.join(tmp, "a.html")
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=antigo, caminho_html=saida)
        texto = open(saida, encoding="utf-8").read()
        dados = {d["i"]: d for d in json_mod.loads(re.search(r'<script id="dados" type="application/json">(.*?)</script>', texto, re.S).group(1))}
        esperado = {"X:1": 0, "X:2": 1, "QuintoAndar:3": 0, "X:4": 1, "X:5": 1}
        if {k: v["cs"] for k, v in dados.items()} != esperado:
            falha(f"categoria de custo pendente nos cards: esperado {esperado}, deu { {k: v['cs'] for k, v in dados.items()} }")
        if 'id="f-custo"' not in texto or "custo total pendente" not in texto:
            falha("página de aluguel sem o filtro/selo de custo total pendente")
        if "falha ao ler a página" not in dados["X:4"]["ob"]:
            falha("o motivo da pendência (estado) não aparece no card")
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=antigo, caminho_html=saida, mostrar_filtro_tipo=True)
        venda = open(saida, encoding="utf-8").read()
        if 'id="f-custo"' in venda or '"cs":1' in venda:
            falha("página de venda não deveria ter categoria de custo pendente")


def checar_regressao_cobertura():
    """Classificação dos alertas de busca com 0 resultados e completude do Invicta."""
    def falha(msg):
        achado("ALTO", "regressão/cobertura", msg)

    ok = lambda n, inc=False: (f"2026-10-0{n} 10:00", 100, inc)
    zero = lambda n, inc: (f"2026-10-0{n} 10:00", 0, inc)
    base = [ok(1), ok(2), ok(3), ok(4)]
    casos = [  # (série, gravidade esperada)
        (base + [zero(5, True), ok(6), ok(7), ok(8)], "BAIXO"),         # 0 antigo protegido
        (base + [zero(5, False), ok(6), ok(7), ok(8)], "MÉDIO"),        # 0 antigo silencioso
        (base + [ok(5), ok(6), ok(7), zero(8, True)], "ALTO"),          # 0 na última execução, mesmo protegido
        (base + [ok(5), zero(6, True), zero(7, True), ok(8)], "ALTO"),  # 0 dentro das 3 últimas
        ([zero(n, True) for n in range(1, 8)], "ALTO"),                 # sempre 0
        ([ok(n) for n in range(1, 8)], None),                           # saudável
        (base + [("2026-10-05 10:00", 30, True), ok(6), ok(7), ok(8)], "BAIXO"),  # queda só em busca marcada incompleta
        (base + [("2026-10-05 10:00", 30, False), ok(6), ok(7), ok(8)], "MÉDIO"),  # queda em busca "completa"
    ]
    for serie, esperado in casos:
        r = classificar_buscas({"Site/casa": serie})
        got = r[0][0] if r else None
        if got != esperado:
            falha(f"classificar_buscas: esperado {esperado}, deu {got} para {[n for _, n, _ in serie]}/{[i for _, _, i in serie]}")
    if classificar_buscas({"QuintoAndar/casa": [zero(n, False) for n in range(1, 8)]}):
        falha("QuintoAndar com 0 resultados é normal e não deve alertar")
    from procurador.portais import zap_scraper as zp
    t = zp._titulo_do_link("https://www.zapimoveis.com.br/imovel/aluguel-casa-3-quartos-samambaia-sul-brasilia-df-100m2-id-2915423047/?source=ranking%2Crp")
    if t.startswith("?") or "3 quartos" not in t:
        falha(f"ZAP: título montado do link com query: {t!r}")
    from procurador.nucleo import cidades as cid
    gama = "Casa para locação no bairro Setor Leste no Gama/DF. Apenas 7 minutos do Gama Shopping."
    for esperado, args in (
        ("Gama", ("Brasília", "Brasília, Setor Leste", gama)),                       # caso real ZAP 2918229636
        ("Gama", ("Brasília", "Brasília, Setor Leste", "Casa no Gama Leste, quadra 26")),
        ("Brasília", ("Brasília", "Brasília, Setor Leste", "Casa perto do Gama Shopping")),  # só proximidade
        ("Brasília", ("Brasília", "Brasília, Setor Leste", "Setor Leste da Estrutural, DF")),
        ("Brasília", ("Brasília", "Brasília, Setor Leste", "casa no Novo Gama/DF")),
        ("Brasília", ("Brasília", "Brasília, Asa Sul", gama)),                       # bairro não ambíguo
        ("Planaltina", ("Planaltina", "Brasília, Setor Leste", gama)),               # já resolvida: não mexe
        ("Brasília", ("Brasília", "Brasília, Setor Leste", "")),
    ):
        if (got := cid.refinar_cidade(*args)) != esperado:
            falha(f"refinar_cidade{args}: esperado {esperado}, deu {got}")
    # o parser do journal liga a marca "incompleta" à busca certa
    from collections import defaultdict as dd
    ent = dd(list)
    _ler_buscas_do_journal(
        "2026-10-22T10:55:32-03:00 h python[1]: [Invicta Imóveis] 0 anúncios encontrados.\n"
        "2026-10-22T10:55:32-03:00 h python[1]: [Invicta Imóveis] busca trouxe só 0 anúncio(s) contra 1 ativo(s) — parece incompleta\n"
        "2026-10-22T10:55:32-03:00 h python[1]: [OLX/casa] 5 anúncios encontrados.\n", ent)
    if ent.get("Invicta Imóveis/aluguel") != [["2026-10-22 10:55", 0, True]] or ent.get("OLX/casa") != [["2026-10-22 10:55", 5, False]]:
        falha(f"parser do journal: {dict(ent)}")

    # Invicta: página 1 vazia só é "busca completa" quando o site diz 0 imóveis
    from procurador.portais import invicta_scraper as inv
    pagina_cheia = '<script>var quantidadeDeImoveisEncontrados = 1;</script><a class="new-card" href="/x-1"><span class="price">R$ 2.000,00</span><span class="new-title">t</span><ul class="new-details-ul"><li><span>3 Quartos</span></li></ul></a>'
    casos_inv = [
        ("200 vazio sem total (layout quebrado)", ["<html>erro</html>"], False),
        ("site diz 0 imóveis", ["<script>var quantidadeDeImoveisEncontrados = 0;</script>"], True),
        ("site diz 2 mas nenhum card lido", ["<script>var quantidadeDeImoveisEncontrados = 2;</script>"], False),
        ("1 card = total 1, depois página vazia", [pagina_cheia, "<html></html>"], True),
        ("total 3 mas só 1 card lido", [pagina_cheia.replace("= 1;", "= 3;"), "<html></html>"], False),
    ]
    original, dormir = inv._pegar, inv.time.sleep
    try:
        for nome, paginas, completa in casos_inv:
            fila = list(paginas)
            inv._pegar = lambda url, fila=fila: fila.pop(0) if fila else "<html></html>"
            inv.time.sleep = lambda s: None
            inv.buscar_anuncios(3800, 3)
            if inv.ULTIMA_BUSCA_COMPLETA != completa:
                falha(f"Invicta ({nome}): esperado completa={completa}, deu {inv.ULTIMA_BUSCA_COMPLETA}")
    finally:
        inv._pegar, inv.time.sleep = original, dormir


def _modos_do_site(modulo):
    params = inspect.signature(modulo.buscar_anuncios).parameters
    if "tipo_imovel" in params:
        return [("aluguel", "casa"), ("venda", "casa"), ("venda", "lote")]
    if "modo" in params:
        return [("aluguel", "casa"), ("venda", "casa")]
    return [("aluguel", "casa")]


def checar_online(sites, linhas_por_modo):
    import importlib
    nomes = sites or ["dfimoveis", "invicta", "chavesnamao", "zap", "wimoveis", "netimoveis", "olx", "quintoandar"]
    for nome in nomes:
        modulo = importlib.import_module(f"procurador.portais.{nome}_scraper")
        print(f"\n== {modulo.SITE} (ao vivo)", flush=True)
        inicio = len(achados)
        _checar_site_online(nome, modulo, linhas_por_modo)
        imprimir(achados[inicio:])


def _checar_site_online(nome, modulo, linhas_por_modo):

    if nome == "quintoandar":
        for modo in ("aluguel", "venda"):
            try:
                cand = modulo._buscar_ids_candidatos(modo=modo)
            except Exception as e:
                achado("ALTO", "online/quintoandar", f"{modo}: listagem de ids falhou: {e!r}")
                continue
            vistos = modulo._carregar_ids_vistos(modo=modo)
            salvos = {r["id"] for r in linhas_por_modo[modo] if r["site"] == modulo.SITE}
            perdidos = [i for i in cand if i in vistos and i not in salvos]
            achado("INFO", "online/quintoandar", f"{modo}: {len(cand)} candidatos, {len(cand) - len([i for i in cand if i in vistos])} nunca vistos, "
                   f"{len(perdidos)} marcados como vistos mas não salvos (filtrados — ou perdidos por erro de rede, ver nota no relatório)")
        return

    for modo, tipo in _modos_do_site(modulo):
        cfg = CONFIG[modo]
        paginas = []
        original = getattr(modulo, "build_url", None)
        if original and "pagina" in inspect.signature(original).parameters:
            def espia(pagina, *a, _o=original, **k):
                paginas.append(pagina)
                return _o(pagina, *a, **k)
            modulo.build_url = espia
        kwargs = {"preco_max": cfg["preco_max"], "quartos_min": cfg["quartos_min"]}
        params = inspect.signature(modulo.buscar_anuncios).parameters
        if "modo" in params:
            kwargs["modo"] = modo
        if "tipo_imovel" in params:
            kwargs["tipo_imovel"] = tipo
        padrao = params["max_paginas"].default if "max_paginas" in params else None
        if padrao:
            kwargs["max_paginas"] = padrao * 3
        try:
            if nome == "olx":
                if tipo == "lote":
                    continue
                with modulo.abrir_navegador() as pg:
                    resultado = modulo.buscar_anuncios(pg, **kwargs)
            else:
                resultado = modulo.buscar_anuncios(**kwargs)
        except Exception as e:
            achado("ALTO", f"online/{nome}", f"{modo}/{tipo}: buscar_anuncios levantou {e!r}")
            continue
        finally:
            if original:
                modulo.build_url = original

        if modo == "venda":
            # mesmos cortes que o scan de venda aplica antes de salvar/checar presença
            from procurador.jobs import venda as main_venda
            resultado = main_venda._filtrar_preco_minimo_lote(main_venda._filtrar_por_area(resultado, tipo), tipo)
        rotulo = f"{modulo.SITE} {modo}/{tipo}"
        if not resultado:
            achado("ALTO", f"online/{nome}", f"{rotulo}: busca ao vivo devolveu 0 anúncios")
            continue
        if not getattr(modulo, "ULTIMA_BUSCA_COMPLETA", True):
            achado("MÉDIO", f"online/{nome}", f"{modulo.SITE} {modo}/{tipo}: mesmo com {kwargs.get('max_paginas')} páginas a busca não chegou ao fim")
        if padrao and paginas and max(paginas) > padrao:
            achado("ALTO", f"online/{nome}",
                   f"{rotulo}: precisou de {max(paginas)} páginas, mas o scan normal para em {padrao} — anúncios além disso nunca são vistos")
        ids = {a["id"] for a in resultado}
        ativos = [r for r in linhas_por_modo[modo]
                  if r["site"] == modulo.SITE and not r["excluido"] and (modo == "aluguel" or _tipo(r) == tipo)]
        fora = [r for r in ativos if r["id"] not in ids]
        removidos_vivos = [r for r in linhas_por_modo[modo] if r["site"] == modulo.SITE and r["id"] in ids
                           and r["excluido"] == "anúncio removido"]
        achado("INFO", f"online/{nome}", f"{rotulo}: {len(resultado)} na busca ao vivo, {len(ativos)} ativos no CSV, "
               f"{len(fora)} ativos que não vieram na busca, {len(removidos_vivos)} marcados 'removido' mas presentes na busca")
        if removidos_vivos:
            achado("ALTO", f"online/{nome}", f"{rotulo}: {len(removidos_vivos)} anúncio(s) escondido(s) como 'removido' mas no ar",
                   map(_ex, removidos_vivos))

        # descrição: o parser de detalhe ainda funciona? (sem isso os filtros de texto nunca rodam)
        amostra = resultado[0]
        try:
            if nome == "olx":
                with modulo.abrir_navegador() as pg:
                    det = modulo.buscar_detalhe(pg, amostra["link"])
            else:
                det = modulo.buscar_detalhe(amostra["link"])
        except Exception as e:
            achado("ALTO", f"online/{nome}", f"{rotulo}: buscar_detalhe levantou {e!r}")
            continue
        if det.get("bloqueado"):
            achado("INFO", f"online/{nome}", f"{rotulo}: página de detalhe bloqueada agora (não deu pra testar o parser)")
        elif not det.get("descricao") or not det.get("fotos"):
            achado("ALTO", f"online/{nome}",
                   f"{rotulo}: detalhe sem {'descrição' if not det.get('descricao') else 'fotos'} — parser quebrado? filtros de texto não rodam",
                   [amostra["link"]])


# -------------------------------------------------------------------- relatório

def main():
    online = "--online" in sys.argv
    sites = [a for a in sys.argv[1:] if not a.startswith("--")]
    print(f"Verificação {datetime.now():%Y-%m-%d %H:%M}{' (com testes ao vivo)' if online else ''}\n", flush=True)

    linhas = {m: carregar(m) for m in CSV}
    if "--so-online" not in sys.argv:
        for modo, ls in linhas.items():
            checar_dados(modo, ls)
        checar_regressao()
        checar_logs()
        imprimir(achados)
    if online or "--so-online" in sys.argv:
        checar_online(sites, linhas)

    contagem = Counter(a[0] for a in achados)
    print(f"\nResumo: {contagem['ALTO']} alto, {contagem['MÉDIO']} médio, {contagem['BAIXO']} baixo, {contagem['INFO']} info")
    sys.exit(1 if contagem["ALTO"] else 0)


if __name__ == "__main__":
    main()

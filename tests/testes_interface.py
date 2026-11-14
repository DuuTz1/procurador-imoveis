"""Testes funcionais da página de aluguel num navegador real (Playwright/Chromium).

Duas partes, ambas somente leitura (não mexem em CSV, histórico nem jobs):
  1. FIXTURE: gera uma página a partir de um CSV temporário com cenários de preço
     conhecidos e a serve em localhost numa porta livre.
  2. AO VIVO: confere a página real (http://localhost:8001/anuncios.html por padrão)
     com as mesmas verificações de consistência cards x contador x mapa.
     Também carrega a página de venda como teste de compatibilidade.

    ./.venv/bin/python -m tests.testes_interface            # fixture + página real
    ./.venv/bin/python -m tests.testes_interface --sem-vivo # só a fixture
    ./.venv/bin/python -m tests.testes_interface --url http://localhost:8001

Sai com código 1 se algum teste falhar. O mapa depende do Leaflet (unpkg.com): sem
rede, os testes de mapa são marcados como PULADO (e não como aprovados)."""
import argparse
import contextlib
import functools
import http.server
import io
import json
import os
import re
import sys
import tempfile
import threading

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:  # permite rodar como script (python tests/x.py) além de -m
    sys.path.insert(0, RAIZ)

from playwright.sync_api import sync_playwright

from procurador.nucleo import caminhos, filtros
from procurador.web import gerar_pagina
from procurador.nucleo import store

RESULTADOS: list[tuple[str, str, str]] = []  # (estado, nome, detalhe)


def check(nome, condicao, detalhe=""):
    RESULTADOS.append(("OK" if condicao else "FALHOU", nome, "" if condicao else str(detalhe)))
    return condicao


def pular(nome, motivo):
    RESULTADOS.append(("PULADO", nome, motivo))


# ------------------------------------------------------------------ fixture

def _linha(i, aluguel, cond=None, site="X", status=None, cidade="Gama", quartos="3", foto=True, titulo=None):
    """Linha de CSV como o pipeline a deixaria (exclusão calculada pelo filtro real)."""
    r = {"id": str(i), "site": site, "titulo": titulo or f"Casa {i}", "link": f"https://exemplo/{i}",
         "cidade": cidade, "localizacao": cidade, "quartos": quartos, "banheiros": "2", "area_m2": "120",
         "excluido": "", "vezes_ausente": "0", "detalhe_ok": "1", "tipo_imovel": "casa",
         "encontrado_em": f"2026-10-{10 + i % 15:02d} 10:00",
         "imagens": "https://exemplo/foto.jpg" if foto else "",
         "preco_num": str(aluguel), "preco": f"R$ {aluguel:,}".replace(",", ".")}
    if cond is not None:
        total = aluguel + cond
        r.update(preco_aluguel=str(aluguel), condominio=str(cond), preco_num=str(total),
                 preco=f"R$ {total:,}".replace(",", "."), condominio_status="CONFIRMADO")
    elif status:
        r["condominio_status"] = status
    r["excluido"] = filtros.motivo_exclusao(r["titulo"], cidade=cidade, preco_num=float(r["preco_num"]), preco_max=3800)
    return r


CENARIOS = {  # id -> (descrição, linha, deve aparecer, pendente)
    1: ("confirmado, total 3.500 (< teto)", _linha(1, 3000, 500), True, False),
    2: ("confirmado, total exatamente 3.800", _linha(2, 3300, 500), True, False),
    3: ("confirmado, total 4.000 (> teto)", _linha(3, 3400, 600), False, False),
    4: ("aluguel 3.500, condomínio não informado", _linha(4, 3500, status="NAO_INFORMADO"), True, True),
    5: ("aluguel 3.900 pendente (já acima do teto)", _linha(5, 3900, status="PENDENTE"), False, True),
    6: ("QuintoAndar 3.700 (preço já é o total)", _linha(6, 3700, site="QuintoAndar", cidade="Taguatinga"), True, False),
    7: ("pendente sem coordenada nem foto", _linha(7, 2800, status="FALHA_EXTRACAO", cidade="Cidade Sem Centroide", foto=False), True, True),
    8: ("pendente, 4 quartos, outra cidade", _linha(8, 2500, quartos="4", cidade="Sobradinho", status="PENDENTE"), True, True),
    9: ("confirmado, 4 quartos, outra cidade", _linha(9, 2000, 100, quartos="4", cidade="Sobradinho"), True, False),
}


@contextlib.contextmanager
def servir(diretorio):
    class Silencioso(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Silencioso, directory=diretorio))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ ajudantes de página

JS_PATCH_MAPA = """() => {
  if (!window.L || window.__patched) return !!window.L;
  var orig = L.map; window.__patched = true;
  L.map = function (a, b) { var m = orig.call(L, a, b); window.__map = m; return m; };
  return true;
}"""

JS_MARCADORES = """() => { var out = [];
  if (!window.__map) return out;
  window.__map.eachLayer(function (l) { if (l.getLatLng && l.options && l.options.fillColor)
    out.push({cor: l.options.fillColor, popup: l.getPopup() ? l.getPopup().getContent() : ''}); });
  return out; }"""


def carregar(browser, url):
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    pg = ctx.new_page()
    erros_js, falhas_rede = [], []
    pg.on("pageerror", lambda e: erros_js.append(str(e)))
    pg.on("console", lambda m: erros_js.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.on("requestfailed", lambda r: falhas_rede.append(r.url))
    pg.goto(url, wait_until="load", timeout=60000)
    pg.wait_for_selector(".card", timeout=30000)
    return ctx, pg, erros_js, falhas_rede


def dados_da_pagina(pg):
    return {d["i"]: d for d in pg.evaluate("JSON.parse(document.getElementById('dados').textContent)")}


def carregar_todos_os_cards(pg):
    for _ in range(400):  # o IntersectionObserver também carrega lotes: clica só se ainda houver
        if pg.evaluate("(() => { var b = document.getElementById('mais'); if (b.hidden) return true; b.click(); return false; })()"):
            break
        pg.wait_for_timeout(20)


def contador(pg):
    t = pg.locator("#f-contador").inner_text()
    m = re.match(r"(\d+) de (\d+) anúncios · (\d+) com custo total confirmado, (\d+) com custo pendente", t)
    return tuple(int(x) for x in m.groups()) if m else None, t


def cards_na_tela(pg):
    """Ids e se têm selo/asterisco de pendência, lidos do DOM (não dos dados)."""
    return pg.evaluate("""() => Array.from(document.querySelectorAll('#grid .card')).map(c => ({
      id: c.dataset.id, preco: (c.querySelector('.preco')||{}).innerText || '',
      selo: !!c.querySelector('.selo-pendente'), titulo_selo: (c.querySelector('.selo-pendente')||{title:''}).title,
      classe_pendente: (c.querySelector('.preco')||{classList:{contains:()=>false}}).classList.contains('pendente'),
      local: (c.querySelector('.local')||{}).innerText || '' }))""")


def estado_da_ui(pg, dados, prefixo, esperado_ids=None):
    """Confere contador x cards (todos carregados) x dados; devolve (ids, pendentes)."""
    carregar_todos_os_cards(pg)
    cards = cards_na_tela(pg)
    ids = [c["id"] for c in cards]
    pend_dom = {c["id"] for c in cards if c["selo"]}
    pend_dados = {i for i in ids if dados[i]["cs"]}
    tupla, texto = contador(pg)
    check(f"{prefixo}: contador legível", tupla is not None, texto)
    if tupla:
        exibidos, total, conf, pend = tupla
        check(f"{prefixo}: contador = cards na tela ({len(ids)})", exibidos == len(ids) == conf + pend, texto)
        check(f"{prefixo}: pendentes do contador = selos no DOM ({len(pend_dom)})", pend == len(pend_dom), texto)
        check(f"{prefixo}: confirmados do contador = cards sem selo", conf == len(ids) - len(pend_dom), texto)
    check(f"{prefixo}: selo/asterisco/classe coerentes com o dado (cs)",
          pend_dom == pend_dados and all(c["classe_pendente"] == c["selo"] and c["preco"].endswith("*") == c["selo"] for c in cards),
          [c for c in cards if c["selo"] != bool(dados[c["id"]]["cs"]) or c["preco"].endswith("*") != c["selo"]][:3])
    check(f"{prefixo}: sem cards repetidos", len(ids) == len(set(ids)))
    if esperado_ids is not None:
        check(f"{prefixo}: conjunto exibido = esperado", set(ids) == set(esperado_ids), (sorted(ids), sorted(esperado_ids)))
    return ids, pend_dom


def conferir_mapa(pg, dados, prefixo, ids_listagem):
    if not pg.evaluate(JS_PATCH_MAPA):
        pular(f"{prefixo}: mapa", "Leaflet indisponível (sem rede para unpkg.com)")
        return
    if pg.locator("#mapa").is_hidden():
        pg.locator("#f-mapa").click()
        pg.wait_for_timeout(600)
    marcadores = pg.evaluate(JS_MARCADORES)
    esperados = [dados[i] for i in ids_listagem if dados[i]["la"] is not None]
    pend_esperados = sum(1 for d in esperados if d["cs"])
    laranja = [m for m in marcadores if m["cor"] == "#f0a030"]
    azul = [m for m in marcadores if m["cor"] == "#2d7dd2"]
    check(f"{prefixo}: mapa tem um marcador por anúncio da listagem com coordenada ({len(esperados)})",
          len(marcadores) == len(esperados), (len(marcadores), len(esperados)))
    check(f"{prefixo}: marcadores laranja = pendentes ({pend_esperados}); azuis = confirmados",
          len(laranja) == pend_esperados and len(azul) == len(esperados) - pend_esperados, (len(laranja), len(azul)))
    check(f"{prefixo}: popups pendentes avisam 'custo total pendente' e os confirmados não",
          all("custo total pendente" in m["popup"] for m in laranja) and not any("custo total pendente" in m["popup"] for m in azul))


# ------------------------------------------------------------------ cenários

def testar_fixture(browser):
    with tempfile.TemporaryDirectory() as tmp:
        csv_ = os.path.join(tmp, "anuncios.csv")
        store.salvar_todos(csv_, [c[1] for c in CENARIOS.values()])
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=os.path.join(tmp, "anuncios.html"))
        with servir(tmp) as base:
            ctx, pg, erros, _ = carregar(browser, base + "/anuncios.html")
            dados = dados_da_pagina(pg)
            check("fixture: página carrega sem erros de JavaScript", not erros, erros)

            # cenários de preço
            esperados_visiveis = {f"X:{i}" if c[1]["site"] == "X" else f"{c[1]['site']}:{i}"
                                  for i, c in CENARIOS.items() if c[2]}
            for i, (desc, lin, visivel, pendente) in CENARIOS.items():
                chave = f"{lin['site']}:{i}"
                check(f"fixture/preço: {desc} -> {'exibido' if visivel else 'descartado'}", (chave in dados) == visivel,
                      lin["excluido"])
                if visivel and chave in dados:
                    check(f"fixture/preço: {desc} -> {'pendente' if pendente else 'confirmado'}",
                          bool(dados[chave]["cs"]) == pendente, dados[chave])
            ids, pend = estado_da_ui(pg, dados, "fixture/todos", esperados_visiveis)
            cards = {c["id"]: c for c in cards_na_tela(pg)}
            check("fixture/preço: total confirmado 3.500 mostra R$ 3.500 sem asterisco",
                  cards["X:1"]["preco"] == "R$ 3.500 ⓘ" and not cards["X:1"]["selo"], cards["X:1"])
            check("fixture/preço: total exatamente 3.800 é exibido como confirmado",
                  cards["X:2"]["preco"] == "R$ 3.800 ⓘ" and not cards["X:2"]["selo"], cards["X:2"])
            check("fixture/preço: pendente mostra o aluguel com asterisco e selo, nunca como confirmado",
                  cards["X:4"]["preco"] == "R$ 3.500 *" and cards["X:4"]["selo"] and "não informa" in cards["X:4"]["titulo_selo"], cards["X:4"])
            check("fixture/preço: QuintoAndar sem selo (preço já é o total)",
                  not cards["QuintoAndar:6"]["selo"] and cards["QuintoAndar:6"]["preco"] == "R$ 3.700", cards["QuintoAndar:6"])
            check("fixture/preço: motivo da falha de extração aparece no selo",
                  "falha ao ler a página" in cards["X:7"]["titulo_selo"], cards["X:7"]["titulo_selo"])
            check("fixture: card sem foto usa imagem substituta (sem erro)", "no-logo" in pg.evaluate(
                "document.querySelector('.card[data-id=\"X:7\"] img').src"))
            conferir_mapa(pg, dados, "fixture/todos", ids)
            todos_n = len(ids)

            # filtro Custo total
            for valor, esperado in (("confirmado", {k for k in esperados_visiveis if not dados[k]["cs"]}),
                                    ("pendente", {k for k in esperados_visiveis if dados[k]["cs"]}),
                                    ("", esperados_visiveis)):
                pg.select_option("#f-custo", valor)
                ids, pend = estado_da_ui(pg, dados, f"fixture/custo={valor or 'todos'}", esperado)
                if valor == "confirmado":
                    check("fixture/custo=confirmado: nenhum pendente", not pend)
                if valor == "pendente":
                    check("fixture/custo=pendente: só pendentes", pend == set(ids) and ids)
                conferir_mapa(pg, dados, f"fixture/custo={valor or 'todos'}", ids)

            # preço: aluguel de pendente não é tratado como total confirmado
            pg.select_option("#f-custo", "confirmado")
            pg.fill("#f-preco", "3600")
            ids, _ = estado_da_ui(pg, dados, "fixture/confirmado+preço<=3600", {"X:1", "X:9"})
            check("fixture: total confirmado 3.800 sai com teto de filtro 3.600", "X:2" not in ids)
            pg.select_option("#f-custo", "")
            ids, pend = estado_da_ui(pg, dados, "fixture/todos+preço<=3600", {"X:1", "X:9", "X:4", "X:7", "X:8"})
            check("fixture: no teto 3.600 o pendente (aluguel 3.500) aparece SÓ rotulado como pendente",
                  pend == {"X:4", "X:7", "X:8"}, pend)
            pg.fill("#f-preco", "3000")
            estado_da_ui(pg, dados, "fixture/preço<=3000", {"X:7", "X:8", "X:9"})
            pg.fill("#f-preco", "")

            # quartos e cidade, combinados com custo
            pg.select_option("#f-quartos", "4")
            estado_da_ui(pg, dados, "fixture/4+ quartos", {"X:8", "X:9"})
            pg.select_option("#f-custo", "confirmado")
            ids, pend = estado_da_ui(pg, dados, "fixture/4+ quartos+confirmado", {"X:9"})
            pg.select_option("#f-quartos", "0"); pg.select_option("#f-custo", "")
            pg.select_option("#f-cidade", "Sobradinho")
            estado_da_ui(pg, dados, "fixture/cidade=Sobradinho", {"X:8", "X:9"})
            pg.select_option("#f-custo", "pendente")
            ids, pend = estado_da_ui(pg, dados, "fixture/Sobradinho+pendente", {"X:8"})
            conferir_mapa(pg, dados, "fixture/Sobradinho+pendente", ids)
            pg.select_option("#f-custo", "confirmado"); pg.select_option("#f-quartos", "4"); pg.fill("#f-preco", "1000")
            estado_da_ui(pg, dados, "fixture/combinação sem resultado", set())
            check("fixture: mensagem de vazio visível quando nada passa", pg.locator("#vazio").is_visible())

            # "Meus marcados": ocultar/ver/desfazer
            pg.locator("#f-limpar").click()
            pg.locator('.card[data-id="X:1"] .acao.descartar').click()
            pg.locator('.card[data-id="X:2"] .acao.visto').click()
            check("fixture/marcados: card ocultado some da lista padrão", pg.locator('.card[data-id="X:1"]:not([hidden])').count() == 0)
            check("fixture/marcados: contagens nas opções (1 ocultado, 1 visto)",
                  pg.locator("#f-marcados option").nth(1).inner_text() == "Só ocultados (1)"
                  and pg.locator("#f-marcados option").nth(2).inner_text() == "Só vistos (1)",
                  pg.locator("#f-marcados").inner_text())
            pg.select_option("#f-marcados", "ocultados")
            ids, _ = estado_da_ui(pg, dados, "fixture/só ocultados", {"X:1"})
            pg.locator('.card[data-id="X:1"] .acao.descartar').click()  # desfazer
            check("fixture/marcados: desfazer tira o card da visão 'só ocultados'", pg.locator('#grid .card:not([hidden])').count() == 0)
            pg.select_option("#f-marcados", "vistos")
            estado_da_ui(pg, dados, "fixture/só vistos", {"X:2"})
            pg.reload(); pg.wait_for_selector(".card")
            check("fixture/marcados: filtro e marcações sobrevivem à recarga",
                  pg.locator("#f-marcados").input_value() == "vistos" and pg.locator("#f-marcados option").nth(2).inner_text() == "Só vistos (1)")
            pg.locator("#f-limpar").click()
            pg.evaluate("localStorage.clear()")

            # "Excluídos pelo sistema": ver o que o filtro cortou, com o motivo
            pg.locator("#f-limpar").click()
            rotulos = pg.locator("#f-excluidos option").all_inner_texts()
            check("fixture/excluídos: opções com contagem por motivo", rotulos[1] == "Todos os excluídos (2)" and any("acima do preço" in r and "(2)" in r for r in rotulos), rotulos)
            pg.select_option("#f-excluidos", "*")
            carregar_todos_os_cards(pg)
            vis = pg.evaluate("Array.from(document.querySelectorAll('#grid .card')).map(c => [c.dataset.id, (c.querySelector('.selo-excluido')||{}).innerText || ''])")
            check("fixture/excluídos: mostra só os excluídos (X:3 e X:5), cada um com o motivo",
                  sorted(v[0] for v in vis) == ["X:3", "X:5"] and all("acima do preço" in v[1] for v in vis), vis)
            check("fixture/excluídos: contador diz que são excluídos", "2 de 2 anúncios excluídos pelo sistema" in pg.locator("#f-contador").inner_text(), pg.locator("#f-contador").inner_text())
            pg.select_option("#f-excluidos", "")
            carregar_todos_os_cards(pg)
            check("fixture/excluídos: voltar a 'Não mostrar' traz só os elegíveis e sem selo de excluído",
                  pg.locator("#grid .card").count() == todos_n and pg.locator(".selo-excluido").count() == 0)

            # limpar filtros restaura tudo
            pg.locator("#f-limpar").click()
            ids, _ = estado_da_ui(pg, dados, "fixture/limpar filtros", esperados_visiveis)
            check("fixture: 'limpar filtros' zera o seletor de custo", pg.locator("#f-custo").input_value() == "")
            check("fixture: nº de cards após limpar = nº inicial", len(ids) == todos_n)
            check("fixture: sem erros de JavaScript após toda a interação", not erros, erros)
            ctx.close()


def testar_filtros_ao_voltar(browser):
    """Filtros e posição na lista sobrevivem a recarregar a aba (recarga automática, aba
    descartada pelo celular) e a voltar de outra página; 'limpar' zera a URL."""
    linhas = []
    for i in range(1, 121):  # > 2 lotes de 48 cards, pra testar a rolagem
        r = _linha(i, 2000 + i, 300, quartos="4" if i % 2 else "3")
        r["area_m2"] = "250" if i % 3 == 0 else "120"  # 40 com 250 m²
        r["encontrado_em"] = f"2026-10-{1 + i % 28:02d} {i % 24:02d}:00"
        r["tipo_imovel"] = "lote" if i % 5 == 0 else "casa"
        linhas.append(r)
    com_250 = {f"X:{i}" for i in range(1, 121) if i % 3 == 0}
    com_250_4q = {f"X:{i}" for i in range(1, 121) if i % 3 == 0 and i % 2}
    with tempfile.TemporaryDirectory() as tmp:
        csv_ = os.path.join(tmp, "anuncios.csv")
        store.salvar_todos(csv_, linhas)
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=os.path.join(tmp, "anuncios.html"))
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=os.path.join(tmp, "venda.html"),
                               mostrar_filtro_tipo=True, mostrar_filtro_financiamento=True)
        with open(os.path.join(tmp, "outra.html"), "w") as f:
            f.write("<p>anúncio</p>")
        with servir(tmp) as base:
            ctx, pg, erros, _ = carregar(browser, base + "/anuncios.html")
            dados = dados_da_pagina(pg)
            ids_todos = len(dados)
            pg.fill("#f-area", "200")
            estado_da_ui(pg, dados, "voltar/área ≥ 200", com_250)
            pg.select_option("#f-quartos", "4")
            pg.check("#f-esconder-vistos")
            check("voltar: filtros vão pra URL", pg.evaluate("location.hash") == "#area=200&quartos=4&sem_vistos=1",
                  pg.evaluate("location.hash"))

            def conferir(prefixo):
                pg.wait_for_selector(".card", timeout=30000)
                valores = (pg.input_value("#f-area"), pg.input_value("#f-quartos"), pg.is_checked("#f-esconder-vistos"))
                check(f"{prefixo}: campos restaurados", valores == ("200", "4", True), valores)
                estado_da_ui(pg, dados, prefixo, com_250_4q)

            pg.reload(wait_until="load")
            conferir("voltar/recarregar a aba")
            pg.goto(base + "/outra.html")
            pg.go_back(wait_until="load")
            conferir("voltar/botão voltar do navegador")

            # aba nova (o que o celular faz ao descartar a aba): só a URL sobrevive
            pg2 = ctx.new_page()
            pg2.goto(pg.url, wait_until="load")
            pg2.wait_for_selector(".card")
            check("voltar/aba recarregada do zero: área e quartos restaurados",
                  (pg2.input_value("#f-area"), pg2.input_value("#f-quartos")) == ("200", "4"))
            pg2.close()

            # abrir um anúncio (nova aba) e voltar: nada muda
            with ctx.expect_page() as nova:
                pg.locator("#grid .card .card-body").first.click()
            nova.value.close()
            check("voltar/depois de abrir um anúncio: filtros intactos", pg.input_value("#f-area") == "200")
            check("voltar/anúncio aberto fica como visto e some com 'esconder vistos'",
                  len(cards_na_tela(pg)) == len(com_250_4q) - 1 or pg.locator("#grid .card:not([hidden])").count() == len(com_250_4q) - 1)

            pg.locator("#f-limpar").click()
            check("voltar: 'limpar filtros' tira os filtros da URL", pg.evaluate("location.hash") == "", pg.evaluate("location.hash"))
            pg.reload(wait_until="load")
            pg.wait_for_selector(".card")
            check("voltar: depois de limpar e recarregar, sem filtro", contador(pg)[1].startswith(f"{ids_todos} de {ids_todos}"),
                  contador(pg)[1])

            # opção que não existe mais / lixo na URL: cai no padrão sem erro
            pg.goto(base + "/anuncios.html#cidade=Lugar%20Nenhum&quartos=9&area=150&xyz=1")
            pg.reload(wait_until="load")
            pg.wait_for_selector(".card")
            check("voltar/URL inválida: select inexistente volta ao padrão",
                  (pg.input_value("#f-cidade"), pg.input_value("#f-quartos"), pg.input_value("#f-area")) == ("", "0", "150"))

            # posição na lista: rola até o 3º lote, recarrega e volta pro mesmo ponto
            pg.locator("#f-limpar").click()
            carregar_todos_os_cards(pg)
            pg.evaluate("window.scrollTo(0, document.body.scrollHeight - 1500)")
            pg.wait_for_timeout(300)
            y_antes = pg.evaluate("window.scrollY")
            n_antes = len(cards_na_tela(pg))
            pg.reload(wait_until="load")
            pg.wait_for_selector(".card")
            pg.wait_for_timeout(300)
            y_depois, n_depois = pg.evaluate("window.scrollY"), len(cards_na_tela(pg))
            check("voltar/rolagem: cards já carregados voltam", n_depois >= n_antes > 48, (n_antes, n_depois))
            check("voltar/rolagem: volta pro mesmo ponto", y_antes > 2000 and abs(y_depois - y_antes) < 50, (y_antes, y_depois))

            # 'só novos' não some ao recarregar (a base da última visita fica fixa na aba)
            pg.evaluate("localStorage.setItem('procurador_imoveis_novos_desde', '2026-10-15 00:00'); sessionStorage.clear()")
            pg.reload(wait_until="load")
            pg.check("#f-so-novos")
            n_novos = contador(pg)[1]
            pg.reload(wait_until="load")
            pg.wait_for_timeout(200)
            check("voltar/só novos: mesmos novos depois de recarregar", pg.is_checked("#f-so-novos")
                  and contador(pg)[1] == n_novos and not n_novos.startswith("0 de"), (n_novos, contador(pg)[1]))
            check("voltar: sem erros de JavaScript", not erros, erros)
            ctx.close()

            # página de venda: filtro de tipo também volta
            ctx, pg, erros, _ = carregar(browser, base + "/venda.html")
            pg.select_option("#f-tipo", "lote")
            pg.fill("#f-area", "200")
            pg.reload(wait_until="load")
            pg.wait_for_selector(".card")
            lotes_250 = {f"X:{i}" for i in range(1, 121) if i % 15 == 0}
            check("voltar/venda: tipo e área restaurados", (pg.input_value("#f-tipo"), pg.input_value("#f-area")) == ("lote", "200"))
            carregar_todos_os_cards(pg)
            check("voltar/venda: só lotes ≥ 200 m²", {c["id"] for c in cards_na_tela(pg)} == lotes_250)
            check("voltar/venda: sem erros de JavaScript", not erros, erros)
            ctx.close()


def testar_so_novos(browser):
    """'Só novos desde a última visita': a base só avança quando a pessoa volta depois de horas
    sem usar a página. Antes avançava a cada carregamento — reabrir minutos depois (ou outra
    aba recarregar sozinha) zerava os novos e o filtro mostrava a lista vazia."""
    horas = ["2026-11-10 10:00", "2026-11-12 20:00", "2026-11-13 06:00", "2026-11-13 08:30", "2026-11-13 12:30"]
    linhas = []
    for i, quando in enumerate(horas, 1):
        r = _linha(i, 2000 + i, 300)
        r["encontrado_em"] = quando
        linhas.append(r)
    depois_de = lambda base: sum(1 for h in horas if h > base)
    BASE, USO = "procurador_imoveis_novos_desde", "procurador_imoveis_ultima_visita"
    with tempfile.TemporaryDirectory() as tmp:
        csv_ = os.path.join(tmp, "anuncios.csv")
        store.salvar_todos(csv_, linhas)
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=os.path.join(tmp, "anuncios.html"))
        with servir(tmp) as base:
            ctx = browser.new_context(viewport={"width": 1300, "height": 900})
            erros = []

            def abrir(agora):
                ctx.clock.set_fixed_time(agora)
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: erros.append(str(e)))
                pg.goto(base + "/anuncios.html", wait_until="load")
                pg.wait_for_selector(".card")
                return pg

            def so_novos(pg):
                pg.check("#f-so-novos")
                n = len(cards_na_tela(pg))
                pg.uncheck("#f-so-novos")
                return n

            guardado = lambda pg, chave: pg.evaluate("k => localStorage.getItem(k)", chave)

            pg = abrir("2026-11-13T09:00:00")
            check("só novos/1ª visita: vale o que entrou nas últimas 24 h", guardado(pg, BASE) == "2026-11-12 09:00"
                  and so_novos(pg) == depois_de("2026-11-12 09:00") == 4, (guardado(pg, BASE), so_novos(pg)))
            check("só novos: rótulo mostra a contagem e a base", "(4 desde 12/11 09:00)" in pg.inner_text("#f-so-novos-rotulo"),
                  pg.inner_text("#f-so-novos-rotulo"))
            check("só novos: carregar a página visível conta como uso", guardado(pg, USO) == "2026-11-13 09:00", guardado(pg, USO))

            pg2 = abrir("2026-11-13T09:10:00")  # reabriu minutos depois: era aqui que zerava
            check("só novos/reabrir minutos depois: continua mostrando os novos", so_novos(pg2) == 4
                  and guardado(pg2, BASE) == "2026-11-12 09:00", (so_novos(pg2), guardado(pg2, BASE)))
            check("só novos: resumo de novos aparece ao reabrir", pg2.is_visible("#resumo-novos"))

            ctx.clock.set_fixed_time("2026-11-13T12:40:00")  # aba esquecida recarrega sozinha
            pg2.evaluate("sessionStorage.setItem('procurador_imoveis_recarga_auto', '1')")
            pg2.reload(wait_until="load")
            pg2.wait_for_selector(".card")
            # (a base já passa pro último uso de verdade, 09:10 — é o que a pessoa vai ver ao voltar)
            check("só novos/recarga automática: não conta como uso da página", guardado(pg2, USO) == "2026-11-13 09:10"
                  and guardado(pg2, BASE) == "2026-11-13 09:10", (guardado(pg2, USO), guardado(pg2, BASE)))

            pg3 = abrir("2026-11-13T13:00:00")  # voltou horas depois: nova visita
            check("só novos/voltar horas depois: base vira o último uso", guardado(pg3, BASE) == "2026-11-13 09:10"
                  and so_novos(pg3) == depois_de("2026-11-13 09:10") == 1, (guardado(pg3, BASE), so_novos(pg3)))
            pg4 = abrir("2026-11-13T13:05:00")
            check("só novos/reabrir na mesma visita: mesma base e mesmos novos", guardado(pg4, BASE) == "2026-11-13 09:10"
                  and so_novos(pg4) == 1, (guardado(pg4, BASE), so_novos(pg4)))

            pg4.evaluate("k => localStorage.setItem(k, 'lixo')", BASE)  # base corrompida não quebra a página
            pg5 = abrir("2026-11-13T13:06:00")
            check("só novos/base inválida: recomeça das últimas 24 h", guardado(pg5, BASE) == "2026-11-12 13:06", guardado(pg5, BASE))
            check("só novos: sem erros de JavaScript", not erros, erros)
            ctx.close()


def testar_pagina_real(browser, base):
    ctx, pg, erros, falhas = carregar(browser, base + "/anuncios.html")
    dados = dados_da_pagina(pg)
    check("real: página de aluguel carrega sem erros de JavaScript", not erros, erros)
    check("real: página tem o filtro 'Custo total'", pg.locator("#f-custo").count() == 1)
    ids, pend = estado_da_ui(pg, dados, "real/todos")
    check("real: paginação carrega todos os anúncios (cards = dados)", len(ids) == len(dados), (len(ids), len(dados)))
    cards = cards_na_tela(pg)
    check("real: todo card tem preço e localização", all(c["preco"] and c["local"] for c in cards))
    check("real: confirmados sem selo/asterisco", all(not c["selo"] and not c["preco"].endswith("*")
          for c in cards if not dados[c["id"]]["cs"]))
    check("real: QuintoAndar nunca pendente", all(not dados[i]["cs"] for i in dados if i.startswith("QuintoAndar:")))
    with open(caminhos.arquivo("config.json"), encoding="utf-8") as f:
        teto = json.load(f)["preco_max"]  # o teto é o que o usuário configurou, não um valor fixo
    check(f"real: nenhum anúncio acima do teto configurado (R$ {teto}) na listagem",
          all(0 < d["pn"] <= teto for d in dados.values()), [d["pn"] for d in dados.values() if not 0 < d["pn"] <= teto][:5])
    n_total = len(ids)
    conferir_mapa(pg, dados, "real/todos", ids)
    for valor in ("confirmado", "pendente"):
        pg.select_option("#f-custo", valor)
        esperado = {i for i, d in dados.items() if bool(d["cs"]) == (valor == "pendente")}
        ids, p = estado_da_ui(pg, dados, f"real/custo={valor}", esperado)
        check(f"real/custo={valor}: {'só pendentes' if valor == 'pendente' else 'nenhum pendente'}",
              (p == set(ids)) if valor == "pendente" else not p)
        conferir_mapa(pg, dados, f"real/custo={valor}", ids)
    pg.select_option("#f-custo", "")
    cidades = [o for o in pg.locator("#f-cidade option").evaluate_all("els => els.map(e => e.value)") if o]
    cidade = max(cidades, key=lambda c: sum(1 for d in dados.values() if d["c"] == c))
    pg.select_option("#f-cidade", cidade)
    estado_da_ui(pg, dados, f"real/cidade={cidade}", {i for i, d in dados.items() if d["c"] == cidade})
    pg.select_option("#f-quartos", "4")
    estado_da_ui(pg, dados, f"real/cidade={cidade}+4 quartos", {i for i, d in dados.items() if d["c"] == cidade and d["qn"] >= 4})
    pg.select_option("#f-cidade", ""); pg.select_option("#f-quartos", "0")
    pg.fill("#f-preco", "3000")
    ids, _ = estado_da_ui(pg, dados, "real/preço<=3000", {i for i, d in dados.items() if d["pn"] and d["pn"] <= 3000})
    pg.select_option("#f-custo", "confirmado")
    estado_da_ui(pg, dados, "real/preço<=3000+confirmado", {i for i, d in dados.items() if d["pn"] and d["pn"] <= 3000 and not d["cs"]})
    pg.select_option("#f-custo", ""); pg.fill("#f-preco", "")
    pg.select_option("#f-ordem", "preco-asc")
    ids, _ = estado_da_ui(pg, dados, "real/ordem por preço")
    pns = [dados[i]["pn"] for i in ids]
    check("real: ordenação por menor preço", pns == sorted(pns))
    pg.locator("#f-limpar").click()
    ids, _ = estado_da_ui(pg, dados, "real/limpar")
    check("real: limpar filtros volta ao total", len(ids) == n_total, (len(ids), n_total))
    sem_coord = sum(1 for d in dados.values() if d["la"] is None)
    sem_foto = sum(1 for d in dados.values() if not d["f"])
    check(f"real: anúncios sem coordenada ({sem_coord}) e sem foto ({sem_foto}) não geraram erro", not erros, erros)
    check("real: sem erros de JavaScript no fim da interação", not erros, erros)
    if falhas:
        pular("real: recursos externos", f"{len(falhas)} requisição(ões) de rede falharam (tiles/imagens) — {falhas[:2]}")
    ctx.close()


def testar_venda(browser, base):
    ctx, pg, erros, _ = carregar(browser, base + "/anuncios_venda.html")
    dados = dados_da_pagina(pg)
    check("venda: carrega sem erros de JavaScript", not erros, erros)
    check("venda: sem filtro/selo de custo pendente", pg.locator("#f-custo").count() == 0 and not any(d.get("cs") for d in dados.values()))
    tx = pg.locator("#f-contador").inner_text()
    check("venda: contador no formato antigo", re.match(r"\d+ de \d+ anúncios$", tx) is not None, tx)
    check("venda: exibe cards", pg.locator("#grid .card").count() > 0)
    ctx.close()


def testar_csv_antigo():
    with tempfile.TemporaryDirectory() as tmp:
        antigo = os.path.join(tmp, "a.csv")
        cab = [x for x in store.CAMPOS if not x.startswith("condominio_")]
        import csv
        with open(antigo, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cab, restval="", extrasaction="ignore")
            w.writeheader()
            w.writerow({"id": "1", "site": "X", "titulo": "t", "preco_num": "100", "condominio": "50", "link": "l1"})
        store.salvar_um(antigo, {"id": "2", "site": "X", "titulo": "u", "preco_num": "200", "link": "l2", "imagens": []})
        linhas = store.carregar_todos(antigo)
        check("csv antigo: legível e alinhado depois de salvar_um",
              [l["id"] for l in linhas] == ["1", "2"] and linhas[0]["condominio"] == "50" and linhas[1]["preco_num"] == "200"
              and linhas[0]["condominio_status"] == "")
    for nome in ("anuncios.csv", "anuncios_venda.csv"):
        caminho = caminhos.arquivo(nome)  # os dados ficam em dados/ (antes: na raiz; o teste pulava em silêncio)
        if os.path.exists(caminho):
            with open(caminho, newline="", encoding="utf-8") as f:
                cabecalho = next(csv.reader(f))
            linhas = store.carregar_todos(caminho)
            check(f"csv real {nome}: legível ({len(linhas)} linhas) com todas as colunas", (not linhas or all(c in linhas[0] for c in store.CAMPOS)) and  # instalação nova: CSV vazio
                  all(c in store.CAMPOS for c in cabecalho), cabecalho)


def testar_zap_cards_fora_da_tela(browser):
    """Regressão: o ZAP entrega cards ainda não renderizados (innerText vazio, conteúdo no DOM).
    Antes ~2/3 dos cards eram descartados em silêncio."""
    from procurador.portais import zap_scraper as z

    def card(i, escondido):
        preco = "R$ 3.%d00" % i
        miolo = (f'<div data-cy="rp-cardProperty-price-txt"><p><span>{preco}</span><span>/mês</span></p>'
                 '<p>Cond. não informado • IPTU isento</p></div>'
                 '<div data-cy="rp-cardProperty-location-txt"><h2>Casa para alugar com 90 m², 3 quartos em</h2><p>Gama Leste, Brasília</p></div>'
                 '<div data-cy="rp-cardProperty-bedroomQuantity-txt"><span>Quantidade de quartos</span><span>3</span></div>'
                 '<div data-cy="rp-cardProperty-bathroomQuantity-txt"><span>Quantidade de banheiros</span><span>2</span></div>'
                 '<div data-cy="rp-cardProperty-propertyArea-txt"><span>Tamanho do imóvel</span><span>90 m²</span></div>')
        envoltorio = f'<div style="content-visibility:hidden">{miolo}</div>' if escondido else miolo
        return f'<a href="https://www.zapimoveis.com.br/imovel/aluguel-casa-3-quartos-gama-brasilia-df-90m2-id-{9000 + i}/">{envoltorio}</a>'

    pg = browser.new_page()
    pg.set_content("<body>" + card(1, False) + card(2, True) + card(3, True) +
                   '<a href="https://www.zapimoveis.com.br/imovel/x-id-9999/"><div data-cy="rp-cardProperty-price-txt"></div></a></body>')
    antigo = pg.evaluate("Array.from(document.querySelectorAll('[data-cy=\"rp-cardProperty-price-txt\"]')).filter(e => !e.innerText.trim()).length")
    check("zap: (reprodução) 2 cards não renderizados + 1 vazio têm innerText vazio, conteúdo só no DOM", antigo == 3, antigo)
    cards = pg.evaluate(z._JS_CARDS)
    anuncios = [z._montar_anuncio(c) for c in cards]
    check("zap: leitura devolve os 4 cards", len(cards) == 4, len(cards))
    lidos = [a for a in anuncios if a]
    check("zap: cards escondidos são lidos (3 de 3 com preço)", {a["id"] for a in lidos} == {"9001", "9002", "9003"}, [a and a["id"] for a in anuncios])
    check("zap: preço, quartos, banheiros, área e local dos cards escondidos corretos",
          all(a["preco_num"] == int("3%d00" % (int(a["id"]) - 9000)) and a["quartos"] == "3" and a["banheiros"] == "2"
              and a["area_m2"] == 90 and a["localizacao"] == "Brasília, Gama Leste" for a in lidos), lidos)
    check("zap: card realmente vazio é contado como sem conteúdo (busca parcial)", sum(1 for c in cards if not c["preco"]) == 1)
    pg.close()


def testar_grupos_e_selos(browser):
    """Mesmo imóvel em vários portais = um card só (com o link de cada portal); selos de
    confiança (descrição não lida / página não conferida) e mudança de preço."""
    from datetime import datetime, timedelta
    agora = datetime.now()
    f = lambda d: (agora - timedelta(days=d)).strftime("%Y-%m-%d %H:%M")

    def casa(i, site, local, aluguel, quando, **extra):
        r = _linha(i, aluguel, 0, site=site, titulo=f"Casa {site} {i}")
        r.update({"localizacao": local, "cidade": "Taguatinga", "encontrado_em": quando, "pagina_verificada_em": f(0), **extra})
        return r

    linhas = [
        casa(1, "OLX", "Brasília, Taguatinga Norte", 2500, f(5)),                       # dono do grupo (mais antigo)
        casa(2, "ZAP Imóveis", "Brasília, Taguatinga Norte", 2500, f(2)),               # mesmo imóvel, outro portal
        casa(3, "OLX", "Brasília, Taguatinga Norte", 2500, f(1)),                       # mesmo portal: NÃO junta
        casa(4, "OLX", "Brasília, Taguatinga Sul", 3000, f(4), detalhe_ok=""),          # descrição não lida
        casa(5, "ZAP Imóveis", "Brasília, Taguatinga Sul", 3100, f(9), pagina_verificada_em=f(6)),  # não conferida há 6 dias
        casa(6, "OLX", "Brasília, Taguatinga Centro", 2800, f(3), preco_anterior="3200", preco_mudou_em=f(1)),   # baixou
        casa(7, "OLX", "Brasília, Taguatinga Centro", 3300, f(3), preco_anterior="3000", preco_mudou_em=f(1)),   # subiu
        casa(8, "OLX", "Brasília, Taguatinga Centro", 2900, f(3), preco_anterior="3500", preco_mudou_em=f(60)),  # mudança antiga
    ]
    with tempfile.TemporaryDirectory() as tmp:
        csv_ = os.path.join(tmp, "anuncios.csv")
        store.salvar_todos(csv_, linhas)
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=csv_, caminho_html=os.path.join(tmp, "anuncios.html"))
        with servir(tmp) as base:
            ctx, pg, erros_js, _ = carregar(browser, base + "/anuncios.html")
            dados = dados_da_pagina(pg)
            visiveis = lambda: pg.evaluate("Array.from(document.querySelectorAll('#grid .card')).filter(c => !c.hidden).map(c => c.dataset.id)")
            check("grupo: 8 anúncios viram 7 cards", len(dados) == 7 and len(visiveis()) == 7, sorted(dados))
            dono = dados.get("OLX:1", {})
            check("grupo: o card é do anúncio mais antigo e leva o outro portal dentro",
                  [o["i"] for o in dono.get("o", [])] == ["ZAP Imóveis:2"] and "ZAP Imóveis:2" not in dados, dono.get("o"))
            check("grupo: anúncio do mesmo portal fica separado, com selo de possível duplicata",
                  "OLX:3" in dados and dados["OLX:3"]["d"] == 1 and not dados["OLX:3"].get("o"))
            card = pg.locator('.card[data-id="OLX:1"]')
            check("grupo: selo mostra '+1' e o link do outro portal",
                  card.locator(".selo-site").inner_text() == "OLX +1"
                  and card.locator(".outros-portais a").get_attribute("href") == "https://exemplo/2")
            check("grupo: contador conta cards", pg.locator("#f-contador").inner_text().startswith("7 de 7"), pg.locator("#f-contador").inner_text())
            pg.select_option("#f-site", "ZAP Imóveis")
            check("grupo: filtro pelo outro portal mostra o card do grupo", set(visiveis()) == {"OLX:1", "ZAP Imóveis:5"}, visiveis())
            pg.select_option("#f-site", "")
            pg.fill("#f-busca", "Casa ZAP Imóveis 2")
            check("grupo: busca acha pelo título do outro portal", visiveis() == ["OLX:1"], visiveis())
            pg.fill("#f-busca", "")
            # marcação feita no outro anúncio do grupo vale pro card
            pg.evaluate("localStorage.setItem('procurador_imoveis_estado', JSON.stringify({'ZAP Imóveis:2': {descartado: true}}))")
            pg.reload(); pg.wait_for_selector(".card")
            check("grupo: ocultar vale pro grupo inteiro", "OLX:1" not in visiveis() and len(visiveis()) == 6)
            pg.select_option("#f-marcados", "ocultados")
            check("grupo: aparece em 'Só ocultados'", visiveis() == ["OLX:1"], visiveis())
            pg.locator('.card[data-id="OLX:1"] .acao.descartar').click()
            pg.select_option("#f-marcados", "")
            check("grupo: desfazer o ocultar limpa a marcação do grupo todo", "OLX:1" in visiveis())
            # selos de confiança
            avisos = lambda i: pg.locator(f'.card[data-id="{i}"] .avisos-card span').all_inner_texts()
            check("selo: descrição ainda não lida", avisos("OLX:4") == ["descrição ainda não lida"], avisos("OLX:4"))
            check("selo: página não conferida há 6 dias", avisos("ZAP Imóveis:5") == ["página não conferida há 6 dias"], avisos("ZAP Imóveis:5"))
            check("selo: anúncio conferido e lido não tem aviso", avisos("OLX:6") == [])
            # mudança de preço
            mudou = lambda i: pg.locator(f'.card[data-id="{i}"] .mudou-preco').all_inner_texts()
            check("preço: baixou", mudou("OLX:6") == ["↓ baixou R$ 400 (era R$ 3.200)"], mudou("OLX:6"))
            check("preço: subiu", mudou("OLX:7") == ["↑ subiu R$ 300 (era R$ 3.000)"], mudou("OLX:7"))
            check("preço: mudança de 60 dias atrás não aparece", mudou("OLX:8") == [])
            pg.check("#f-baixou")
            check("preço: filtro 'Baixaram de preço'", visiveis() == ["OLX:6"] and "baixou=1" in pg.evaluate("location.hash"), visiveis())
            check("grupos/selos: sem erro de JavaScript", not erros_js, erros_js)
            ctx.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8001")
    ap.add_argument("--sem-vivo", action="store_true")
    args = ap.parse_args()
    testar_csv_antigo()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for etapa, args_etapa in ((testar_zap_cards_fora_da_tela, ()), (testar_fixture, ()), (testar_filtros_ao_voltar, ()), (testar_so_novos, ()), (testar_grupos_e_selos, ()), (testar_pagina_real, (args.url,)), (testar_venda, (args.url,))):
                if args.sem_vivo and etapa in (testar_pagina_real, testar_venda):
                    continue
                try:
                    etapa(browser, *args_etapa)
                except Exception as erro:  # um erro de harness/página vira falha, não aborta o resto
                    check(f"{etapa.__name__}: terminou sem exceção", False, f"{type(erro).__name__}: {str(erro)[:300]}")
        finally:
            browser.close()
    falhas = [r for r in RESULTADOS if r[0] == "FALHOU"]
    for estado, nome, det in RESULTADOS:
        if estado != "OK":
            print(f"[{estado}] {nome}" + (f"\n        {det}" if det else ""))
    ok = sum(1 for r in RESULTADOS if r[0] == "OK")
    print(f"\n{ok} aprovado(s), {len(falhas)} falha(s), {sum(1 for r in RESULTADOS if r[0] == 'PULADO')} pulado(s)")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())

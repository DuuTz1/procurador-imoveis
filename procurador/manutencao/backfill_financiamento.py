"""Preenche aceita_financiamento pros anúncios de venda que já tinham a
descrição completa (detalhe_ok=1) ANTES desse campo existir — completar_fotos
(em procurador/jobs/venda.py) só reprocessa quem ainda não tem detalhe_ok=1, então esses
anúncios antigos nunca seriam revisitados sozinhos pelo scan normal.

Roda uma vez. Se sobrar pendência (site bloqueou no meio do caminho), é só
rodar de novo depois — só revisita quem ainda está com aceita_financiamento
em branco (idempotente, não insiste em quem já foi checado).

    ./.venv/bin/python -m procurador.manutencao.backfill_financiamento
"""
import time

from procurador.portais import dfimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import olx_scraper
from procurador.portais import quintoandar_scraper
from procurador.portais import zap_scraper
from procurador.portais import wimoveis_scraper
from procurador.portais import chavesnamao_scraper
from procurador.portais import netimoveis_scraper
from procurador.nucleo.bloqueio import trava_scan
from procurador.nucleo.store import carregar_todos, salvar_todos
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.jobs.venda import CAMINHO_CSV, _aceita_financiamento

# mesmos limites por execução usados no scan normal (procurador/jobs/venda.py), pra não
# arriscar bloqueio revisitando os sites mais sensíveis rápido demais.
LIMITES = {
    "DF Imóveis": 150, "Invicta Imóveis": 50, "QuintoAndar": 350,
    "ZAP Imóveis": 25, "WImóveis": 25, "Chaves na Mão": 100,
    "Netimóveis": 25, "OLX": 60,
}

MODULOS_SIMPLES = [
    dfimoveis_scraper, invicta_scraper, quintoandar_scraper,
    zap_scraper, wimoveis_scraper, chavesnamao_scraper, netimoveis_scraper,
]


def _pendentes(todos: list, site: str) -> list:
    pendentes = [
        r for r in todos
        if r.get("site") == site and not r.get("excluido") and not r.get("aceita_financiamento")
        # só quem já teve a descrição checada: os pendentes ganham a marcação no próprio
        # completar_fotos (procurador/jobs/venda.py / procurador/jobs/completar_venda.py), sem visitar duas vezes
        and r.get("detalhe_ok") == "1"
    ]
    pendentes.sort(key=lambda r: r.get("encontrado_em", ""))
    return pendentes


def _revisar(site: str, buscar_detalhe_fn, todos: list, limite: int) -> int:
    pendentes = _pendentes(todos, site)
    if not pendentes:
        return 0

    atualizados = 0
    for r in pendentes[:limite]:
        detalhe = buscar_detalhe_fn(r["link"])
        if detalhe["bloqueado"]:
            print(f"[{site}] começou a bloquear as visitas — parando por aqui "
                  f"({len(pendentes) - atualizados} ainda pendente(s), roda de novo depois).")
            break
        r["aceita_financiamento"] = _aceita_financiamento(r["titulo"], detalhe["descricao"]) or "0"
        atualizados += 1
        time.sleep(0.3)

    if atualizados:
        print(f"[{site}] {atualizados} anúncio(s) revisado(s) pra financiamento.")
    return atualizados


def main():
    with trava_scan(base="venda") as obtida:
        if not obtida:
            print("Já tem uma busca rodando agora — pulando pra não mexer no CSV ao mesmo tempo. "
                  "Rode de novo daqui a pouco.")
            return
        _main()


def _main():
    todos = carregar_todos(CAMINHO_CSV)
    total_pendente = sum(1 for r in todos if not r.get("excluido") and not r.get("aceita_financiamento")
                         and r.get("detalhe_ok") == "1")
    print(f"{total_pendente} anúncio(s) de venda ainda sem informação de financiamento.\n")

    total_atualizados = 0

    for modulo in MODULOS_SIMPLES:
        total_atualizados += _revisar(modulo.SITE, modulo.buscar_detalhe, todos, LIMITES[modulo.SITE])

    if _pendentes(todos, "OLX"):
        with olx_scraper.abrir_navegador() as pagina_browser:
            total_atualizados += _revisar(
                "OLX", lambda link: olx_scraper.buscar_detalhe(pagina_browser, link),
                todos, LIMITES["OLX"],
            )

    salvar_todos(CAMINHO_CSV, todos)
    print(f"\n{total_atualizados} anúncio(s) atualizado(s) no total.")

    caminho_pagina = gerar_pagina(
        caminho_csv=CAMINHO_CSV,
        caminho_html=CAMINHO_CSV.replace(".csv", ".html"),
        titulo_pagina="Procurador de Imóveis à Venda",
        link_config="/configuracao_venda.html",
        link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
        mostrar_filtro_tipo=True,
        mostrar_filtro_financiamento=True,
    )
    if caminho_pagina:
        print(f"Página atualizada: {caminho_pagina}")

    restante = sum(1 for r in todos if not r.get("excluido") and not r.get("aceita_financiamento")
                   and r.get("detalhe_ok") == "1")
    if restante:
        print(f"\n{restante} anúncio(s) ainda pendente(s) (algum site bloqueou no meio do caminho) "
              f"— rode este script de novo mais tarde pra completar.")


if __name__ == "__main__":
    main()

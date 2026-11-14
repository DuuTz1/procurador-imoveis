"""Corrige a cidade de anúncios do OLX já processados (detalhe_ok=1) que foram
salvos com a localização do PERFIL DO ANUNCIANTE em vez da do imóvel — bug
corrigido em procurador/portais/olx_scraper.py (buscar_detalhe agora usa o endereço estruturado
da página de detalhe, mais confiável que o texto do card de busca). Revisita
cada anúncio pra pegar a cidade certa, nos dois modos (aluguel e venda), já
que o scraper é o mesmo dos dois.

O OLX bloqueia rápido (às vezes só 1-2 visitas por execução), então é normal
precisar rodar este script várias vezes ao longo de alguns dias pra dar conta
de todo o backlog. Marca cada anúncio já revisado num arquivo local
(olx_cidade_revisada.txt) pra nunca visitar o mesmo anúncio duas vezes, mesmo
que a cidade dele já estivesse certa (não tem como saber sem checar).

    ./.venv/bin/python -m procurador.manutencao.backfill_cidade_olx
"""
import os
import time

from procurador.portais import olx_scraper
from procurador.nucleo import config as config_mod
from procurador.nucleo.bloqueio import trava_scan
from procurador.nucleo.store import carregar_todos, salvar_todos
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.filtros import motivo_exclusao
from procurador.nucleo import caminhos

CONFIG_ALUGUEL = config_mod.carregar()

DIR = caminhos.pasta_dados()
CAMINHO_CSV_ALUGUEL = os.path.join(DIR, "anuncios.csv")
CAMINHO_CSV_VENDA = os.path.join(DIR, "anuncios_venda.csv")
CAMINHO_PROGRESSO = os.path.join(DIR, "olx_cidade_revisada.txt")
LIMITE_POR_EXECUCAO = 60


def _carregar_progresso() -> set[str]:
    if not os.path.exists(CAMINHO_PROGRESSO):
        return set()
    with open(CAMINHO_PROGRESSO, encoding="utf-8") as f:
        return {linha.strip() for linha in f if linha.strip()}


def _marcar_progresso(chaves: set[str]) -> None:
    with open(CAMINHO_PROGRESSO, "a", encoding="utf-8") as f:
        for chave in chaves:
            f.write(chave + "\n")


def _pendentes(caminho_csv: str, modo: str, revisados: set[str]) -> tuple[list[dict], list[dict]]:
    todos = carregar_todos(caminho_csv)
    pendentes = [
        r for r in todos
        if r["site"] == "OLX" and not r.get("excluido") and r.get("detalhe_ok") == "1"
        and f"{modo}:{r['id']}" not in revisados
    ]
    return todos, pendentes


def main():
    with trava_scan() as obtida:
        if not obtida:
            print("Já tem uma busca rodando agora — pulando pra não mexer no CSV ao mesmo tempo. "
                  "Rode de novo daqui a pouco.")
            return
        _main()


def _main():
    revisados = _carregar_progresso()

    todos_aluguel, pend_aluguel = _pendentes(CAMINHO_CSV_ALUGUEL, "aluguel", revisados)
    todos_venda, pend_venda = _pendentes(CAMINHO_CSV_VENDA, "venda", revisados)
    fila = [("aluguel", r) for r in pend_aluguel] + [("venda", r) for r in pend_venda]
    fila.sort(key=lambda item: item[1].get("encontrado_em", ""))

    print(f"{len(fila)} anúncio(s) do OLX ainda pendente(s) de revisão de cidade "
          f"({len(pend_aluguel)} aluguel, {len(pend_venda)} venda).\n")
    if not fila:
        print("Nada pendente — já revisou tudo que dava pra revisar até agora.")
        return

    novos_revisados: set[str] = set()
    corrigidos = 0
    bloqueado = False

    with olx_scraper.abrir_navegador() as pagina_browser:
        for modo, r in fila[:LIMITE_POR_EXECUCAO]:
            detalhe = olx_scraper.buscar_detalhe(pagina_browser, r["link"])
            if detalhe["bloqueado"]:
                bloqueado = True
                break

            novos_revisados.add(f"{modo}:{r['id']}")
            if detalhe.get("cidade") and detalhe["cidade"] != r.get("cidade"):
                r["localizacao"] = detalhe["cidade"]
                r["cidade"] = detalhe["cidade"]
                if modo == "aluguel":
                    r["excluido"] = motivo_exclusao(
                        r["titulo"], link=r["link"], cidade=r["cidade"],
                        exigir_imovel_inteiro=CONFIG_ALUGUEL["exigir_imovel_inteiro"],
                        exigir_aceita_pet=CONFIG_ALUGUEL["exigir_aceita_pet"],
                    )
                corrigidos += 1
                print(f"[{modo}] {r['id']}: cidade corrigida pra {r['cidade']}"
                      + (" (agora descartado)" if r.get("excluido") else ""))
            time.sleep(0.3)

    if bloqueado:
        print(f"\nOLX começou a bloquear as visitas — parando por aqui "
              f"({len(fila) - len(novos_revisados)} ainda pendente(s), roda de novo depois).")

    _marcar_progresso(novos_revisados)
    salvar_todos(CAMINHO_CSV_ALUGUEL, todos_aluguel)
    salvar_todos(CAMINHO_CSV_VENDA, todos_venda)

    print(f"\n{len(novos_revisados)} anúncio(s) revisado(s) nessa execução, {corrigidos} cidade(s) corrigida(s).")

    caminho = gerar_pagina()
    if caminho:
        print(f"Página atualizada: {caminho}")

    caminho_venda = gerar_pagina(
        caminho_csv=CAMINHO_CSV_VENDA, caminho_html=os.path.join(DIR, "anuncios_venda.html"),
        titulo_pagina="Procurador de Imóveis à Venda", link_config="/configuracao_venda.html",
        link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
        mostrar_filtro_tipo=True, mostrar_filtro_financiamento=True,
    )
    if caminho_venda:
        print(f"Página atualizada: {caminho_venda}")


if __name__ == "__main__":
    main()

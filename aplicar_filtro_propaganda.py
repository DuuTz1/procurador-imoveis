"""Descarta, nos CSVs já salvos, os anúncios cujo título é só chamada comercial
(“Compre sua casa parcelada”, “Saia do aluguel”...) — os novos já saem
descartados em main.py/main_venda.py (filtros.titulo_e_propaganda). Só mexe em
anúncio ainda ativo; quem já estava descartado por outro motivo fica como está.

    ./.venv/bin/python aplicar_filtro_propaganda.py
"""
import main
import main_venda
from bloqueio import trava_scan
from filtros import MOTIVO_PROPAGANDA, titulo_e_propaganda
from gerar_pagina import gerar as gerar_pagina
from store import carregar_todos, salvar_todos


def _aplicar(caminho_csv: str) -> int:
    todos = carregar_todos(caminho_csv)
    n = 0
    for r in todos:
        if not r["excluido"] and titulo_e_propaganda(r["titulo"]):
            r["excluido"] = MOTIVO_PROPAGANDA
            n += 1
            print(f"  {r['site']} {r['id']}: {r['titulo'][:70]}")
    if n:
        salvar_todos(caminho_csv, todos)
    return n


if __name__ == "__main__":
    with trava_scan(esperar_seg=60 * 60) as ok:
        if not ok:
            print("Já tem uma busca rodando — tente de novo daqui a pouco.")
        else:
            a = _aplicar(main.CAMINHO_CSV)
            v = _aplicar(main_venda.CAMINHO_CSV)
            print(f"{a} de aluguel e {v} de venda descartados.")
            if a:
                gerar_pagina()
            if v:
                gerar_pagina(
                    caminho_csv=main_venda.CAMINHO_CSV,
                    caminho_html=main_venda.CAMINHO_CSV.replace(".csv", ".html"),
                    titulo_pagina="Procurador de Imóveis à Venda",
                    link_config="/configuracao_venda.html",
                    link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
                    mostrar_filtro_tipo=True,
                    mostrar_filtro_financiamento=True,
                )

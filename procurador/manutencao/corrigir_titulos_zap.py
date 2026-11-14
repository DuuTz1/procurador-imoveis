"""Corrige, nos CSVs já salvos, os títulos do ZAP que vieram como "?source=ranking%2Crp"
(bug de _titulo_do_link: a query do link virava o título) e resolve o "Setor Leste" ambíguo
do aluguel pela descrição. Só toca nessas linhas; faz backup antes; idempotente.

    ./.venv/bin/python -m procurador.manutencao.corrigir_titulos_zap
"""
import os
import shutil
from datetime import datetime
from pathlib import Path

from procurador.nucleo import cidades
from procurador.nucleo import filtros
from procurador.portais import zap_scraper
from procurador.nucleo.bloqueio import trava_scan
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.store import carregar_todos, salvar_todos
from procurador.nucleo import caminhos

ALUGUEL, VENDA = caminhos.arquivo("anuncios.csv"), caminhos.arquivo("anuncios_venda.csv")  # em dados/ (antes: relativos à raiz)


def corrigir_titulos(linhas):
    n, a_revisar = 0, []
    for r in linhas:
        if r["site"] == zap_scraper.SITE and r["titulo"].startswith("?source"):
            r["titulo"] = zap_scraper._titulo_do_link(r["link"])
            n += 1
            if not r["excluido"] and filtros.motivo_exclusao(r["titulo"], link=r["link"], cidade=r.get("cidade", "")):
                a_revisar.append(r)
    return n, a_revisar


def _main():
    backup = Path(caminhos.pasta("backups")) / f"pre_titulos_zap_{datetime.now():%Y%m%d_%H%M%S}"
    backup.mkdir(parents=True, exist_ok=True)
    for arq in (ALUGUEL, VENDA):
        shutil.copy2(arq, backup / os.path.basename(arq))  # basename: "backup / caminho_absoluto" viraria o próprio caminho
    for arq in (ALUGUEL, VENDA):
        linhas = carregar_todos(arq)
        n, revisar = corrigir_titulos(linhas)
        if arq == ALUGUEL:
            for r in linhas:
                if (r["site"] == zap_scraper.SITE and not r["excluido"] and r["cidade"] == "Brasília"
                        and "setor leste" in cidades._chave(r["localizacao"]).lower()):
                    det = zap_scraper.buscar_detalhe(r["link"])
                    nova = cidades.refinar_cidade(r["cidade"], r["localizacao"], det.get("descricao", ""))
                    print(f"  Setor Leste {r['id']}: {r['cidade']} -> {nova}")
                    r["cidade"] = nova
        salvar_todos(arq, linhas)
        print(f"{arq}: {n} título(s) corrigido(s); {len(revisar)} ativo(s) cujo novo título aciona algum filtro (não alterados):")
        for r in revisar[:10]:
            print("    ", r["id"], r["titulo"][:70], "->", filtros.motivo_exclusao(r["titulo"], link=r["link"], cidade=r.get("cidade", "")))
    gerar_pagina()
    gerar_pagina(caminho_csv=VENDA, caminho_html=str(Path(caminhos.arquivo("anuncios_venda.html"))),
                 titulo_pagina="Procurador de Imóveis à Venda", link_config="/configuracao_venda.html",
                 link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
                 mostrar_filtro_tipo=True, mostrar_filtro_financiamento=True)
    print("Backup em", backup)


if __name__ == "__main__":
    with trava_scan(esperar_seg=20 * 60) as ok:
        _main() if ok else print("Já tem uma busca rodando — tente de novo daqui a pouco.")

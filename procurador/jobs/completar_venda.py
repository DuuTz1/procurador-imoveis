"""Só completa fotos/descrição de anúncios de VENDA pendentes, entre um scan e
outro — mesma ideia do procurador/jobs/olx_completar.py. Com os filtros de URL, a busca de venda
passou a trazer milhares de anúncios por vez, e o scan principal só completa
algumas centenas por execução (no WImóveis cada anúncio precisa de um navegador
novo, ~6s). Enquanto a descrição não é checada, os filtros de texto (preço que é
só a parcela, "não é casa", aceita financiamento) não valem pra aquele anúncio.

Tem prazo (PRAZO_MIN) pra não segurar a trava do CSV na hora dos scans. Roda de
um site por vez, do mais barato pro mais caro, e regera a página no fim."""
import os
import time

from procurador.portais import dfimoveis_scraper
from procurador.portais import chavesnamao_scraper
from procurador.portais import netimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import zap_scraper
from procurador.portais import wimoveis_scraper
from procurador.nucleo.bloqueio import trava_portal, trava_scan
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.jobs.venda import CAMINHO_CSV, completar_fotos
from procurador.nucleo import caminhos

PRAZO_MIN = 12

# (módulo, limite por execução) — os HTTP baratos primeiro, os de navegador por último
ORDEM = [
    (dfimoveis_scraper, 400),
    (chavesnamao_scraper, 200),
    (invicta_scraper, 100),
    (netimoveis_scraper, 60),
    (zap_scraper, 60),
    (wimoveis_scraper, 150),
]


def executar():
    with trava_scan(base="venda") as obtida:
        if not obtida:
            print("Já tem uma busca rodando agora — pulando esta execução.")
            return
        fim = time.time() + PRAZO_MIN * 60
        for n, (modulo, limite) in enumerate(ORDEM):
            # cada site tem sua fatia do tempo que sobrou (o que um não usa passa pros
            # próximos) — senão o DF Imóveis, primeiro e com fila enorme, gastava o prazo
            # todo e o WImóveis, último e o mais lento, nunca andava
            fatia = (fim - time.time()) / (len(ORDEM) - n)
            if fatia <= 0:
                break
            with trava_portal(modulo.SITE, esperar_seg=5 * 60) as livre:
                if not livre:
                    print(f"[{modulo.SITE}] a busca de aluguel está neste portal — fica pra próxima execução.")
                    continue
                with dfimoveis_scraper.sessao_de(modulo):
                    completar_fotos(modulo.SITE, modulo.buscar_detalhe, limite=limite, ate=time.time() + fatia)

        gerar_pagina(
            caminho_csv=CAMINHO_CSV,
            caminho_html=caminhos.arquivo("anuncios_venda.html"),
            titulo_pagina="Procurador de Imóveis à Venda",
            link_config="/configuracao_venda.html",
            link_alternativa=("/anuncios.html", "🔑 Ver imóveis para alugar"),
            mostrar_filtro_tipo=True,
            mostrar_filtro_financiamento=True,
        )


if __name__ == "__main__":
    executar()

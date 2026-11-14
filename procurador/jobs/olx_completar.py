"""Só completa fotos/descrição de anúncios do OLX que ainda estão pendentes —
não busca anúncio novo, não mexe nos outros sites. Pensado pra rodar com
muito mais frequência que o procurador/jobs/aluguel.py (a cada ~20min em vez de 2h), já que o
Cloudflare só libera poucas visitas de detalhe por vez: rodando mais vezes
ao dia, o backlog é consumido bem mais rápido do que esperando só pelo scan
completo. Usa a mesma trava de arquivo que o procurador/jobs/aluguel.py pra nunca escrever no
CSV ao mesmo tempo que ele."""
from procurador.portais import olx_scraper
from procurador.nucleo.bloqueio import trava_portal, trava_scan
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.jobs.aluguel import completar_fotos


def executar():
    with trava_scan() as obtida:
        if not obtida:
            print("Já tem uma busca rodando agora (provavelmente o scan completo "
                  "de 2h) — pulando esta execução.")
            return

        with trava_portal(olx_scraper.SITE, esperar_seg=0) as livre:
            if not livre:
                print("A busca de venda está no OLX agora — pulando esta execução pra não visitar junto.")
                return
            with olx_scraper.abrir_navegador() as pagina_browser:
                completar_fotos(
                    olx_scraper.SITE, lambda link: olx_scraper.buscar_detalhe(pagina_browser, link),
                    limite=40,
                )

        gerar_pagina()


if __name__ == "__main__":
    executar()

"""Aplica "preço = aluguel + condomínio" nos anúncios de ALUGUEL já salvos (os novos
já saem certos de completar_fotos, em procurador/jobs/aluguel.py). Reabre a página de cada anúncio ativo
ainda sem o campo `condominio`, grava o valor confirmado (0 só quando a página diz
R$ 0), refaz o preço total e reaplica o filtro de preço máximo — anúncio que passa do
teto com o condomínio some da página.

Segurança: falha de acesso, timeout, bloqueio ou página sem valor de condomínio NÃO
grava nada (o campo continua em branco = não confirmado, e a página sinaliza que o
total é pendente). Nunca mexe em presença/remoção. Idempotente: só revisita quem está
em branco. Faz backup do CSV em backups/ antes de gravar. O QuintoAndar fica de fora
(o preço dele já é o custo total).

    ./.venv/bin/python -m procurador.manutencao.backfill_condominio                      # todas as fontes
    ./.venv/bin/python -m procurador.manutencao.backfill_condominio "DF Imóveis" ZAP     # só estas (prefixo do nome)
    ./.venv/bin/python -m procurador.manutencao.backfill_condominio OLX --limite 5 --pausa 20   # teste pequeno
"""
import argparse
import shutil
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from procurador.portais import dfimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import olx_scraper
from procurador.portais import zap_scraper
from procurador.portais import wimoveis_scraper
from procurador.portais import chavesnamao_scraper
from procurador.portais import netimoveis_scraper
from procurador.jobs import aluguel as main
from procurador.nucleo.bloqueio import trava_scan
from procurador.nucleo.condominio import (CONFIRMADO, deve_tentar, registrar_tentativa, site_em_espera,
                        status_condominio)
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.store import carregar_todos, salvar_todos
from procurador.nucleo import caminhos

LIMITES = {"DF Imóveis": 150, "Invicta Imóveis": 50, "ZAP Imóveis": 60, "WImóveis": 120,
           "Chaves na Mão": 100, "Netimóveis": 30, "OLX": 80}
MODULOS = [dfimoveis_scraper, invicta_scraper, zap_scraper, wimoveis_scraper,
           chavesnamao_scraper, netimoveis_scraper]


def _nao_confirmados(todos, site):
    return [r for r in todos if r["site"] == site and not r["excluido"] and status_condominio(r) != CONFIRMADO]


def _pendentes(todos, site, agora=None):
    """Quem pode ser visitado agora: não confirmado e fora de espera (política em procurador/nucleo/condominio.py)."""
    return sorted((r for r in _nao_confirmados(todos, site) if deve_tentar(r, agora)),
                  key=lambda r: r.get("encontrado_em", ""))


def _revisar(site, buscar_detalhe_fn, todos, limite, pausa, placar):
    """Visita até `limite` anúncios elegíveis à rechecagem e registra o estado de cada um.
    Só um condomínio lido de verdade altera o preço; o resto fica como estado (nunca R$ 0)."""
    c = placar[site]
    if site_em_espera(todos, site):
        c["fonte_em_espera_por_bloqueio"] += 1
        print(f"[{site}] bloqueou recentemente — em espera, nada visitado.")
        return
    for r in _pendentes(todos, site)[:limite]:
        c["processados"] += 1
        try:
            detalhe = buscar_detalhe_fn(r["link"])
            novo = registrar_tentativa(r, detalhe)
        except Exception as erro:
            novo = registrar_tentativa(r, erro=True)
            c["excecao: " + type(erro).__name__] += 1
        c[novo] += 1
        if novo == "BLOQUEADO":
            print(f"[{site}] bloqueou — parando por aqui, o restante fica pendente.")
            break
        if novo == CONFIRMADO:
            antes = r.get("preco_num")
            r["excluido"] = main.motivo_exclusao(
                r["titulo"], link=r["link"], cidade=r.get("cidade", ""),
                exigir_imovel_inteiro=main.CONFIG["exigir_imovel_inteiro"],
                exigir_aceita_pet=main.CONFIG["exigir_aceita_pet"],
                preco_num=r.get("preco_num") or 0, preco_max=main.PRECO_MAX)
            print(f"  {r['id']}: condomínio {r['condominio']} -> total {r['preco_num']}"
                  + (" (acima do teto, descartado)" if r["excluido"] else ""))
        time.sleep(pausa)


def _fontes(pedidas):
    def vale(site):
        return not pedidas or any(site.lower().startswith(p.lower()) for p in pedidas)
    return vale


def _main(pedidas, limite_arg, pausa):
    todos = carregar_todos(main.CAMINHO_CSV)
    vale = _fontes(pedidas)
    sites = [s for s in LIMITES if vale(s)]
    antes = {s: len(_nao_confirmados(todos, s)) for s in sites}
    print("Não confirmados antes:", antes, "\n")

    backup = Path(caminhos.pasta("backups")) / f"pre_backfill_condominio_{datetime.now():%Y%m%d_%H%M%S}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(main.CAMINHO_CSV, backup / Path(main.CAMINHO_CSV).name)

    placar = {s: Counter() for s in LIMITES}
    for modulo in MODULOS:
        if vale(modulo.SITE):
            _revisar(modulo.SITE, modulo.buscar_detalhe, todos, limite_arg or LIMITES[modulo.SITE], pausa, placar)
    if vale("OLX") and _pendentes(todos, "OLX") and not site_em_espera(todos, "OLX"):
        with olx_scraper.abrir_navegador() as pg:
            _revisar("OLX", lambda link: olx_scraper.buscar_detalhe(pg, link), todos,
                     limite_arg or LIMITES["OLX"], pausa, placar)
    salvar_todos(main.CAMINHO_CSV, todos)
    gerar_pagina()

    print("\n== Resultado ==")
    for s in sites:
        print(f"[{s}] não confirmados {antes[s]} -> {len(_nao_confirmados(todos, s))} | {dict(placar[s])}")
        print("     estados:", dict(Counter(status_condominio(r) for r in _nao_confirmados(todos, s))))
    print(f"Backup em {backup}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("fontes", nargs="*", help="prefixo do nome da fonte (padrão: todas)")
    ap.add_argument("--limite", type=int, default=0, help="máximo de anúncios por fonte")
    ap.add_argument("--pausa", type=float, default=0.3, help="segundos entre visitas")
    args = ap.parse_args()
    with trava_scan(esperar_seg=20 * 60) as ok:
        if not ok:
            print("Já tem uma busca rodando — tente de novo daqui a pouco.")
        else:
            _main(args.fontes, args.limite, args.pausa)

"""Relê a descrição dos anúncios de ALUGUEL ativos e reaplica os filtros de texto atuais.

Serve quando uma regra de filtro nova (ex.: "não é sozinha no lote") precisa valer também
para anúncios que já tinham sido checados com a regra antiga — a descrição não fica salva
no CSV. Duas fases, para não segurar a trava dos arquivos durante as visitas:
  1) lê as páginas SEM trava (OLX devagar, parando no primeiro bloqueio) e guarda o
     resultado em rechecagem_descricoes.json (retomável: quem já foi lido não é relido);
  2) com a trava, por pouco tempo, marca como excluído só quem continua ativo e agora
     aciona algum filtro. Nunca remove/restaura, nem mexe em condomínio ou preço.
Backup do CSV em backups/ antes de gravar.

    ./.venv/bin/python -m procurador.manutencao.rechecar_descricoes [--pausa-olx 8] [--limite-olx 150]
    ./.venv/bin/python -m procurador.manutencao.rechecar_descricoes --ocultos   # o contrário: relê quem está OCULTO por
        # texto (pet / parte do imóvel) e ainda no ar; se a regra de hoje não confirma, volta a exibir
"""
import argparse
import json
import shutil
import time
from datetime import datetime
from pathlib import Path

from procurador.portais import chavesnamao_scraper
from procurador.portais import dfimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import olx_scraper
from procurador.portais import wimoveis_scraper
from procurador.portais import zap_scraper
from procurador.jobs import aluguel as main
from procurador.nucleo.bloqueio import trava_scan
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.store import carregar_todos, salvar_todos
from procurador.nucleo import caminhos

ARQ = Path(caminhos.arquivo("rechecagem_descricoes.json"))
MODULOS = {m.SITE: m for m in (dfimoveis_scraper, invicta_scraper, zap_scraper, wimoveis_scraper, chavesnamao_scraper)}


def _motivo(r, descricao):
    return main.motivo_exclusao(
        r["titulo"], descricao, link=r["link"], cidade=r.get("cidade", ""),
        exigir_imovel_inteiro=main.CONFIG["exigir_imovel_inteiro"],
        exigir_aceita_pet=main.CONFIG["exigir_aceita_pet"],
        preco_num=r.get("preco_num") or 0, preco_max=main.PRECO_MAX)


MOTIVOS_DE_TEXTO = ("aluga só parte do imóvel", "não aceita animais")


def fase_leitura(pausa_olx, limite_olx, ocultos=False):
    feito = {} if ocultos else (json.loads(ARQ.read_text()) if ARQ.exists() else {})
    if ocultos:
        ativos = [r for r in carregar_todos(main.CAMINHO_CSV) if r["excluido"] in MOTIVOS_DE_TEXTO
                  and int(r["vezes_ausente"] or 0) < main.LIMITE_AUSENTE and r["site"] != "QuintoAndar"]
    else:
        ativos = [r for r in carregar_todos(main.CAMINHO_CSV) if not r["excluido"] and r["site"] != "QuintoAndar"]
    pend = [r for r in ativos if f"{r['site']}:{r['id']}" not in feito]
    print(f"{len(ativos)} {'ocultos por texto e ainda no ar' if ocultos else 'ativos'}, {len(pend)} a reler.")
    for site, modulo in MODULOS.items():
        for r in [x for x in pend if x["site"] == site]:
            try:
                det = modulo.buscar_detalhe(r["link"])
            except Exception as e:
                print(f"  [{site}] erro {r['id']}: {type(e).__name__}"); continue
            if det.get("bloqueado"):
                print(f"[{site}] bloqueou — parando esta fonte."); break
            if not det.get("descricao") and not det.get("fotos"):
                continue  # página não carregou: fica para a próxima
            feito[f"{site}:{r['id']}"] = {"motivo": _motivo(r, det["descricao"]), "quando": datetime.now().isoformat(timespec="minutes")}
            time.sleep(0.5)
        if not ocultos:
            ARQ.write_text(json.dumps(feito, ensure_ascii=False))
    olx = [x for x in pend if x["site"] == "OLX"][:limite_olx]
    if olx:
        with olx_scraper.abrir_navegador() as pg:
            for r in olx:
                det = olx_scraper.buscar_detalhe(pg, r["link"])
                if det["bloqueado"]:
                    print("[OLX] bloqueou — parando; o restante fica para outra rodada."); break
                if not det["descricao"] and not det["fotos"]:
                    continue
                feito[f"OLX:{r['id']}"] = {"motivo": _motivo(r, det["descricao"]), "quando": datetime.now().isoformat(timespec="minutes")}
                if not ocultos:
                    ARQ.write_text(json.dumps(feito, ensure_ascii=False))
                time.sleep(pausa_olx)
    if not ocultos:
        ARQ.write_text(json.dumps(feito, ensure_ascii=False))
    return feito


def fase_aplicacao(feito, ocultos=False):
    with trava_scan(esperar_seg=100 * 60) as ok:
        if not ok:
            print("Trava ocupada — nada gravado; rode de novo."); return
        backup = Path(caminhos.pasta("backups")) / f"pre_rechecagem_{datetime.now():%Y%m%d_%H%M%S}"
        backup.mkdir(parents=True, exist_ok=True)
        shutil.copy2(main.CAMINHO_CSV, backup / Path(main.CAMINHO_CSV).name)
        linhas = carregar_todos(main.CAMINHO_CSV)
        novos = []
        for r in linhas:
            res = feito.get(f"{r['site']}:{r['id']}")
            if ocultos:
                if res and r["excluido"] in MOTIVOS_DE_TEXTO and res["motivo"] != r["excluido"]:
                    r["antes"] = r["excluido"]
                    r["excluido"] = res["motivo"]; novos.append(r)
            elif res and res["motivo"] and not r["excluido"]:
                r["excluido"] = res["motivo"]; novos.append(r)
        salvar_todos(main.CAMINHO_CSV, linhas); gerar_pagina()
        print(f"{len(novos)} anúncio(s) {'mudaram de situação' if ocultos else 'passaram a ser excluídos'} (backup em {backup}):")
        for r in novos:
            print(f"  {r['site']}:{r['id']} | {r.get('antes', 'ativo')} -> {r['excluido'] or 'EXIBIDO'} | {r['titulo'][:60]} | {r['link']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pausa-olx", type=float, default=8)
    ap.add_argument("--limite-olx", type=int, default=150)
    ap.add_argument("--ocultos", action="store_true", help="relê os OCULTOS por texto e reexibe quem a regra atual não confirma")
    a = ap.parse_args()
    fase_aplicacao(fase_leitura(a.pausa_olx, a.limite_olx, a.ocultos), a.ocultos)

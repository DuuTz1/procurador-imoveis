"""Importa anúncios do DF Imóveis a partir de páginas SALVAS POR VOCÊ no seu navegador.

O DF Imóveis passou a exigir a verificação anti-robô do Cloudflare e o scraper automático
não a contorna. Enquanto isso durar, dá pra manter o portal na base assim:

  1. No seu navegador, abra a busca de casas para alugar no DF, por exemplo:
       https://www.dfimoveis.com.br/aluguel/df/todos/casa?valorfinal=6000&quartos=3
     (e as páginas seguintes, &pagina=2, 3...; repita com quartos=4 e quartos=5)
  2. Em cada página, Ctrl+S -> "Página da web, somente HTML" -> salve na pasta
     importar_dfimoveis/ (qualquer nome de arquivo).
  3. Opcional, pra aplicar os filtros de pet / parte do imóvel e pegar fotos e condomínio:
     abra os anúncios que interessam e salve a página de cada um na mesma pasta.
  4. Rode:   ./.venv/bin/python -m procurador.jobs.importar_dfimoveis

Entra como uma busca PARCIAL: anúncio novo é salvo, preço/título dos conhecidos são
atualizados, mas ninguém é dado como removido por não estar nas páginas salvas. Os
arquivos processados vão para importar_dfimoveis/processados/.
"""
import re
import shutil
import sys
from pathlib import Path

from procurador.portais import dfimoveis_scraper as df
from procurador.jobs import aluguel as main
from procurador.nucleo.bloqueio import trava_scan
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.store import carregar_ids_existentes, carregar_todos, salvar_todos
from procurador.nucleo import caminhos

PASTA = Path(caminhos.pasta("importar_dfimoveis"))


def ler_pasta(pasta: Path):
    """(cards das páginas de busca, {id: detalhe} das páginas de anúncio, arquivos lidos)."""
    cards, detalhes, lidos = {}, {}, []
    for arq in sorted(pasta.glob("*.htm*")):
        html = arq.read_text(encoding="utf-8", errors="replace")
        achou = False
        for a in df._parse_pagina(html):
            cards[a["id"]] = a
            achou = True
        if 'id="descricaoDoImovel"' in html:
            m = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', html) or re.search(r'property="og:url"[^>]+content="([^"]+)"', html)
            if m:
                detalhes[df._extrair_id(m.group(1).rstrip("/"))] = df._parse_detalhe(html)
                achou = True
        if achou:
            lidos.append(arq)
        else:
            print(f"  (ignorado, não parece página do DF Imóveis: {arq.name})")
    return cards, detalhes, lidos


def importar(pasta: Path = PASTA) -> dict:
    pasta.mkdir(exist_ok=True)
    cards, detalhes, lidos = ler_pasta(pasta)
    if not lidos:
        print(f"Nenhuma página do DF Imóveis em {pasta}/ — veja as instruções no topo deste arquivo.")
        return {}
    anuncios = [a for a in cards.values() if a["preco_num"] and a["preco_num"] <= main.PRECO_MAX
                and a["quartos"] and int(a["quartos"]) >= main.QUARTOS_MIN]
    novos = main.salvar_novos(anuncios, carregar_ids_existentes(main.CAMINHO_CSV))
    resumo = main.atualizar_existentes(anuncios)
    # quem apareceu nas páginas salvas está no ar: zera a contagem de ausência (sem remover ninguém)
    vistos = {a["id"] for a in anuncios}
    todos = carregar_todos(main.CAMINHO_CSV)
    for r in todos:
        if r["site"] == df.SITE and r["id"] in vistos:
            r["vezes_ausente"] = "0"
    salvar_todos(main.CAMINHO_CSV, todos)
    det = {"detalhes_ok": 0}
    if detalhes:
        por_link = {r["link"]: r["id"] for r in todos if r["site"] == df.SITE}
        det = main.completar_fotos(df.SITE, lambda link: detalhes[por_link[link]], limite=len(detalhes), apenas=set(detalhes))
    gerar_pagina()
    destino = pasta / "processados"
    destino.mkdir(exist_ok=True)
    for arq in lidos:
        shutil.move(str(arq), str(destino / arq.name))
    print(f"\nDF Imóveis (importação manual): {len(lidos)} arquivo(s), {len(cards)} anúncio(s) nas buscas, "
          f"{len(anuncios)} dentro dos critérios, {len(novos)} novo(s), {resumo.get('precos_atualizados', 0)} preço(s) atualizado(s), "
          f"{det.get('detalhes_ok', 0)} descrição(ões) aplicada(s).")
    return {"arquivos": len(lidos), "cards": len(cards), "elegiveis": len(anuncios), "novos": len(novos), **resumo, **det}


if __name__ == "__main__":
    with trava_scan(esperar_seg=30 * 60) as ok:
        if not ok:
            sys.exit("Já tem uma busca rodando — tente de novo daqui a pouco.")
        importar()

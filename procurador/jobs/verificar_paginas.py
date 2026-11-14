"""Visita a página de cada anúncio ATIVO e confere se ela ainda existe no portal.

A busca do portal às vezes continua listando (ou o sistema continua exibindo) um anúncio
cuja página já saiu do ar. Aqui o sistema abre o link de cada anúncio ativo num navegador
e classifica:

  EXISTE         a página abre e mostra o anúncio
  NAO_EXISTE     o portal diz com todas as letras que saiu (HTTP 404/410, "Anúncio não
                 encontrado", "não está mais publicado", "vendido/alugado ou indisponível",
                 redirecionou pra página de indisponível / pra home)
  BLOQUEADO      o portal mostrou a verificação anti-robô — não é contornada: a fonte é
                 deixada em paz até a próxima rodada
  INDETERMINADO  erro de rede, página estranha... (não prova nada; tenta de novo depois)

Só NAO_EXISTE mexe no anúncio: ele vira "anúncio removido" (some da página; aparece no
filtro "Excluídos pelo sistema"). O resultado fica nas colunas pagina_status /
pagina_verificada_em. Cada anúncio é revisto no máximo 1x a cada 24 h, os verificados há
mais tempo primeiro; o OLX vai em lote pequeno e devagar. O DF Imóveis é pulado enquanto
estiver bloqueado.

Roda sozinho no fim de cada busca de aluguel (lote pequeno). À mão:

    ./.venv/bin/python -m procurador.jobs.verificar_paginas                  # aluguel, lote maior
    ./.venv/bin/python -m procurador.jobs.verificar_paginas --limite 300 --limite-olx 30
    ./.venv/bin/python -m procurador.jobs.verificar_paginas --venda --limite 200
    ./.venv/bin/python -m procurador.jobs.verificar_paginas --link <url>     # só diagnostica um endereço
"""
import argparse
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlparse

from procurador.nucleo.store import carregar_todos, salvar_todos

EXISTE, NAO_EXISTE, BLOQUEADO, INDETERMINADO = "EXISTE", "NAO_EXISTE", "BLOQUEADO", "INDETERMINADO"
MOTIVO_REMOVIDO = "anúncio removido"
LIMITE_AUSENTE = 2
_FORMATO = "%Y-%m-%d %H:%M"
TITULOS_BLOQUEIO = ("Attention Required", "Cloudflare", "Just a moment")

# frases com que cada portal avisa que o anúncio saiu (texto visível ou título da página)
_SAIU = re.compile(
    r"an[úu]ncio n[ãa]o encontrado"                              # OLX
    r"|essa p[áa]gina n[ãa]o est[áa] mais dispon[íi]vel"         # ZAP
    r"|este an[úu]ncio n[ãa]o est[áa] mais publicado"            # WImóveis
    r"|foi vendido/alugado ou est[áa] indispon[íi]vel"           # Chaves na Mão
    r"|este im[óo]vel n[ãa]o est[áa] mais dispon[íi]vel"         # Netimóveis
    r"|im[óo]vel indispon[íi]vel|im[óo]vel desativado|esse im[óo]vel est[áa] indispon[íi]vel",  # QuintoAndar
    re.IGNORECASE)


def classificar(site: str, link: str, status: int | None, url_final: str, titulo: str, texto: str) -> str:
    titulo, texto = titulo or "", texto or ""
    if any(t in titulo for t in TITULOS_BLOQUEIO):
        return BLOQUEADO
    if status in (403, 429, 503):
        return BLOQUEADO
    if status in (404, 410):
        return NAO_EXISTE
    if _SAIU.search(titulo) or _SAIU.search(texto[:6000]):
        return NAO_EXISTE
    final, original = urlparse(url_final or ""), urlparse(link)
    if "/indisponivel/" in final.path:
        return NAO_EXISTE
    # redirecionou o endereço do anúncio pra página inicial do site (Invicta faz isso)
    if final.netloc and final.netloc == original.netloc and final.path.strip("/") == "" and original.path.strip("/"):
        return NAO_EXISTE
    if status == 200 and len(texto) > 500 and "Classificados de imóveis, carros e motos" not in titulo:
        return EXISTE
    return INDETERMINADO  # inclui a página-casca do Chaves na Mão quando o link ficou velho


def visitar(navegador, link: str) -> tuple[int | None, str, str, str]:
    """(status HTTP, url final, título, texto) — contexto novo a cada visita (cloudflare_forte)."""
    from procurador.portais.cloudflare_forte import pagina_nova
    with pagina_nova(navegador) as pg:
        try:
            resp = pg.goto(link, timeout=30000, wait_until="domcontentloaded")
            pg.wait_for_timeout(3000)
            return (resp.status if resp else None), pg.url, pg.title(), pg.inner_text("body")
        except Exception:
            return None, "", "", ""


def _vencido(r: dict, agora: datetime, intervalo_h: float) -> bool:
    quando = r.get("pagina_verificada_em") or ""
    try:
        return not quando or agora - datetime.strptime(quando, _FORMATO) >= timedelta(hours=intervalo_h)
    except ValueError:
        return True


def rodada(caminho_csv: str, limite: int = 40, limite_olx: int = 8, pausa: float = 2, pausa_olx: float = 10,
           intervalo_h: float = 24, visitar_fn=None, agora: datetime | None = None, fontes_puladas: set | None = None) -> dict:
    """Verifica um lote de anúncios ativos de `caminho_csv` e grava o resultado. Quem chama
    já deve estar com a trava dos arquivos (procurador/jobs/aluguel.py chama no fim da busca)."""
    agora = agora or datetime.now()
    puladas = set(fontes_puladas or ())
    todos = carregar_todos(caminho_csv)
    fila = sorted((r for r in todos if not r.get("excluido") and r["site"] not in puladas and _vencido(r, agora, intervalo_h)),
                  key=lambda r: (r.get("pagina_verificada_em") or "", r.get("encontrado_em") or ""))
    escolhidos, n_olx = [], 0
    for r in fila:
        if r["site"] == "OLX":
            if n_olx >= limite_olx:
                continue
            n_olx += 1
        escolhidos.append(r)
        if len(escolhidos) >= limite:
            break
    resumo, removidos, bloqueadas = Counter(), [], set()
    if not escolhidos:
        return {"verificados": 0, "removidos": [], "pendentes": 0}

    def processar(abrir):
        for r in escolhidos:
            if r["site"] in bloqueadas:
                continue
            status, url_final, titulo, texto = abrir(r["link"])
            veredito = classificar(r["site"], r["link"], status, url_final, titulo, texto)
            resumo[veredito] += 1
            if veredito == BLOQUEADO:
                bloqueadas.add(r["site"])  # deixa a fonte em paz até a próxima rodada
                continue
            r["pagina_status"] = veredito
            if veredito != INDETERMINADO:
                r["pagina_verificada_em"] = agora.strftime(_FORMATO)
            if veredito == NAO_EXISTE:
                r["excluido"] = MOTIVO_REMOVIDO
                r["vezes_ausente"] = str(max(int(r.get("vezes_ausente") or 0), LIMITE_AUSENTE))
                removidos.append(f"{r['site']}:{r['id']} | {r['titulo'][:50]} | {r['link']}")
            time.sleep(pausa_olx if r["site"] == "OLX" else pausa)

    if visitar_fn is not None:
        processar(visitar_fn)
    else:
        from procurador.portais.cloudflare_forte import abrir_navegador
        with abrir_navegador() as nav:
            processar(lambda link: visitar(nav, link))
    salvar_todos(caminho_csv, todos)
    pendentes = sum(1 for r in todos if not r.get("excluido") and _vencido(r, agora, intervalo_h))
    print(f"[páginas] {sum(resumo.values())} anúncio(s) visitados: {dict(resumo)}; {len(removidos)} com página inexistente "
          f"marcados como removidos" + (f"; bloqueio em: {', '.join(sorted(bloqueadas))}" if bloqueadas else "")
          + f"; {pendentes} ainda por verificar nas próximas rodadas.")
    for linha in removidos:
        print(f"    página não existe mais: {linha}")
    return {"verificados": sum(resumo.values()), **resumo, "removidos": removidos, "bloqueadas": sorted(bloqueadas), "pendentes": pendentes}


def fontes_em_espera() -> set:
    """Fontes que não devem ser visitadas agora (DF Imóveis enquanto durar o bloqueio)."""
    try:
        from procurador.portais import dfimoveis_scraper
        # com o desafio do Cloudflare ativo o navegador também é barrado: nem tenta
        return {dfimoveis_scraper.SITE} if dfimoveis_scraper.estado_bloqueio() else set()
    except Exception:
        return set()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--venda", action="store_true")
    ap.add_argument("--limite", type=int, default=150)
    ap.add_argument("--limite-olx", type=int, default=20)
    ap.add_argument("--pausa-olx", type=float, default=10)
    ap.add_argument("--link", help="só diagnostica este endereço, sem gravar nada")
    a = ap.parse_args()
    if a.link:
        from procurador.portais.cloudflare_forte import abrir_navegador
        with abrir_navegador() as nav:
            status, url_final, titulo, texto = visitar(nav, a.link)
        print(classificar("", a.link, status, url_final, titulo, texto), f"| http={status} | {url_final} | {titulo[:80]!r}")
        sys.exit(0)
    from procurador.nucleo.bloqueio import trava_scan
    from procurador.web.gerar_pagina import gerar
    with trava_scan(esperar_seg=100 * 60, base="venda" if a.venda else "aluguel") as ok:
        if not ok:
            sys.exit("Já tem uma busca rodando — tente de novo daqui a pouco.")
        if a.venda:
            from procurador.jobs import venda as main_venda
            rodada(main_venda.CAMINHO_CSV, a.limite, a.limite_olx, pausa_olx=a.pausa_olx, fontes_puladas=fontes_em_espera())
            print("(a página de venda é regenerada na próxima busca de venda)")
        else:
            from procurador.jobs import aluguel as main
            rodada(main.CAMINHO_CSV, a.limite, a.limite_olx, pausa_olx=a.pausa_olx, fontes_puladas=fontes_em_espera())
            gerar()

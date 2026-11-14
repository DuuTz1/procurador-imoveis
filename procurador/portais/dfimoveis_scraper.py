"""Busca anúncios de casas para alugar no DF Imóveis (dfimoveis.com.br).

O site atende um navegador comum, mas barra pedido HTTP direto (urllib) e navegador
"headless" (sem janela) com a tela do Cloudflare — foi isso que zerou a coleta em 09/11/2026.
Por isso este scraper abre um Chromium NORMAL: com janela e com a identidade padrão do
navegador, sem user-agent trocado nem nenhum disfarce. Uma janela pequena abre e fecha
sozinha durante a busca. Sem sessão gráfica (servidor, WSL, contêiner) sobe um Xvfb, uma tela
virtual sem janela, e abre o mesmo navegador nela; sem Xvfb a busca sai incompleta e a página
avisa o motivo.
Se mesmo assim o site mostrar a verificação anti-robô, ela NÃO é contornada: o bloqueio é
registrado e o scraper fica um tempo sem tentar (espera crescente).
"""
import json
import os
import re
import select
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from bs4 import BeautifulSoup

from procurador.nucleo import cidades
from procurador.nucleo import caminhos

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

BASE = "https://www.dfimoveis.com.br"
SITE = "DF Imóveis"


class Bloqueado(Exception):
    """O site respondeu com o desafio anti-robô (não é erro de rede: não adianta repetir)."""


ESPERA_XVFB_S = 15  # quanto esperar o Xvfb ficar pronto


class SemTela(Exception):
    """Sem sessão gráfica e sem Xvfb: o navegador visível não tem onde abrir."""


# por que a última busca/visita não conseguiu abrir o navegador ("" = sem problema); vai para
# execucoes.jsonl e dali para o aviso nas páginas
MOTIVO_INCOMPLETA = ""

ARQUIVO_BLOQUEIO = caminhos.arquivo("dfimoveis_bloqueio.json")
ESPERAS_BLOQUEIO_H = (6, 12, 24)  # 1º, 2º e demais bloqueios seguidos
_FORMATO = "%Y-%m-%d %H:%M"


def estado_bloqueio() -> dict:
    try:
        with open(ARQUIVO_BLOQUEIO, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def em_espera(agora: datetime | None = None) -> bool:
    proxima = estado_bloqueio().get("proxima")
    return bool(proxima) and (agora or datetime.now()) < datetime.strptime(proxima, _FORMATO)


def _registrar_bloqueio(agora: datetime | None = None) -> None:
    agora = agora or datetime.now()
    estado = estado_bloqueio()
    seguidos = int(estado.get("seguidos", 0)) + 1
    espera = ESPERAS_BLOQUEIO_H[min(seguidos, len(ESPERAS_BLOQUEIO_H)) - 1]
    novo = {"desde": estado.get("desde") or agora.strftime(_FORMATO), "seguidos": seguidos,
            "proxima": (agora + timedelta(hours=espera)).strftime(_FORMATO)}
    with open(ARQUIVO_BLOQUEIO, "w", encoding="utf-8") as f:
        json.dump(novo, f)
    print(f"[{SITE}] o site respondeu com o desafio anti-robô (Cloudflare). Não tento de novo antes de "
          f"{novo['proxima']} (bloqueado desde {novo['desde']}).")


def _liberar_bloqueio() -> None:
    if os.path.exists(ARQUIVO_BLOQUEIO):
        os.remove(ARQUIVO_BLOQUEIO)
        print(f"[{SITE}] o site voltou a responder normalmente.")


# Ritmo de gente, não de robô: no teste de 12/11 a 1ª página abriu normal e a 2ª, pedida 1,5 s
# depois, já veio com a verificação anti-robô. Devagar o site tem menos motivo pra barrar (e
# uma busca inteira são só ~15 páginas).
PAUSA_ENTRE_PAGINAS = 9

TITULOS_DESAFIO = ("Just a moment", "Attention Required", "Cloudflare")


def _precisa_de_tela_virtual() -> bool:
    """Linux sem DISPLAY nem WAYLAND_DISPLAY (servidor, WSL, contêiner, ssh sem X)."""
    return sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")


@contextmanager
def _tela_virtual():
    """Dá o DISPLAY a usar: None quando já existe tela; senão sobe um Xvfb (tela virtual, sem
    janela nenhuma) e o encerra ao sair. Sem Xvfb levanta SemTela com o que fazer."""
    if not _precisa_de_tela_virtual():
        yield None
        return
    exe = shutil.which("Xvfb")
    if not exe:
        raise SemTela("não há tela (DISPLAY) e o Xvfb não está instalado; no Debian/Ubuntu: sudo apt install xvfb")
    # -displayfd: o Xvfb escolhe um número livre e o escreve aqui quando está pronto (sem corrida)
    proc = subprocess.Popen([exe, "-displayfd", "1", "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        pronto, _, _ = select.select([proc.stdout], [], [], ESPERA_XVFB_S)
        numero = proc.stdout.readline().strip() if pronto else ""
        if not numero.isdigit():
            raise SemTela(f"o Xvfb não ficou pronto em {ESPERA_XVFB_S:g} s (ele existe, mas não subiu)")
        yield f":{numero}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        proc.stdout.close()


@contextmanager
def _navegador():
    """Uma aba de um Chromium comum (com janela, real ou virtual). Fecha tudo ao sair."""
    from playwright.sync_api import sync_playwright
    with _tela_virtual() as display:
        env = {**os.environ, "DISPLAY": display} if display else None
        with sync_playwright() as p:
            navegador = p.chromium.launch(headless=False, args=["--window-size=1000,800"], env=env)
            try:
                yield navegador.new_page()
            finally:
                navegador.close()


def _navegar(pg, url: str) -> tuple[int | None, str, str, str]:
    """(status HTTP, título, HTML, url final) de uma navegação."""
    resp = pg.goto(url, timeout=45000, wait_until="domcontentloaded")  # o site às vezes leva 5-20s
    pg.wait_for_timeout(1500)
    return (resp.status if resp else None), pg.title(), pg.content(), pg.url


def _pegar(url: str, pg=None) -> str:
    if pg is None:
        with _navegador() as nova:
            return _pegar(url, nova)
    status, titulo, html, _ = _navegar(pg, url)
    if status in (403, 429, 503) or any(t in (titulo or "") for t in TITULOS_DESAFIO):
        _registrar_bloqueio()
        raise Bloqueado(url)
    _liberar_bloqueio()
    return html


def build_url(pagina: int, modo: str = "aluguel", tipo_imovel: str = "casa",
              preco_max: int | None = None, quartos: int | None = None) -> str:
    # tipo_imovel: "casa" ou "lote" (o site usa "lote" mesmo, não "terreno").
    # valorfinal = preço máximo (testado: 16.661 -> 6.819 casas à venda até 900 mil).
    # quartos = EXATAMENTE N, exceto 5 que é "5 ou mais" (testado pelo título da
    # página) — por isso a busca de casa roda uma vez pra cada valor, 3/4/5+.
    url = f"{BASE}/{modo}/df/todos/{tipo_imovel}?pagina={pagina}"
    if preco_max:
        url += f"&valorfinal={preco_max}"
    if quartos:
        url += f"&quartos={quartos}"
    return url


def _numero(texto: str) -> int | None:
    numeros = re.sub(r"[^\d]", "", texto or "")
    return int(numeros) if numeros else None


def _extrair_id(link: str) -> str:
    match = re.search(r"-(\d+)$", link)
    return match.group(1) if match else link


def _parse_pagina(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    anuncios = []
    for card in soup.select("a.imovel-card"):
        href = card.get("href", "").strip()
        if not href:
            continue
        link = href if href.startswith("http") else BASE + href

        preco_el = card.select_one('[itemprop="price"] strong')
        if not preco_el:
            continue
        preco_num = _numero(preco_el.get_text())

        titulo_el = card.select_one("p.text-uppercase")
        subtitulo_el = card.select_one("h3")
        localizacao_el = card.select_one("h2")
        img_el = card.select_one("img")

        titulo = (titulo_el.get_text(strip=True) if titulo_el else "") or \
            (subtitulo_el.get_text(strip=True) if subtitulo_el else "") or \
            (localizacao_el.get_text(" ", strip=True) if localizacao_el else "")

        quartos = banheiros = area_m2 = ""
        for tag in card.select(".imovel-feature > div"):
            texto = tag.get_text(strip=True)
            if "Quarto" in texto:
                quartos = re.sub(r"\D", "", texto)
            elif "Suíte" in texto and not quartos:
                quartos = re.sub(r"\D", "", texto)
            elif "m²" in texto or "m2" in texto:
                area_m2 = re.sub(r"\D", "", texto)

        localizacao = localizacao_el.get_text(" ", strip=True) if localizacao_el else ""
        anuncios.append({
            "id": _extrair_id(link),
            "site": SITE,
            "titulo": titulo,
            "preco": f"R$ {preco_el.get_text(strip=True)}",
            "preco_num": preco_num,
            "localizacao": localizacao,
            "cidade": cidades.extrair(SITE, localizacao),
            "area_m2": area_m2,
            "quartos": quartos,
            "banheiros": banheiros,
            "link": link,
            "imagem": img_el.get("src", "").strip() if img_el else "",
        })
    return anuncios


# False quando a última buscar_anuncios parou antes do fim de verdade (limite de
# páginas, erro de rede, bloqueio) — aí a lista é parcial e quem chama não deve
# concluir que o anúncio que faltou saiu do ar.
ULTIMA_BUSCA_COMPLETA = True


# O preço que o site usa no filtro da URL nem sempre é o do card: anúncio de
# R$ 3.300 sumia com valorfinal=3800. A URL usa um teto folgado e o corte exato
# continua sendo feito em Python, pelo preço do card.
MARGEM_PRECO_URL = 1.5


def _pegar_com_retentativa(url: str, pg=None) -> str:
    # o site às vezes fica lento (2-20s por página) e uma falha isolada encerrava a
    # busca inteira — com esperas crescentes, só desiste se continuar falhando
    for espera in (10, 30):
        try:
            return _pegar(url, pg)
        except Bloqueado:
            raise  # desafio anti-robô: repetir só piora
        except Exception:
            time.sleep(espera)
    return _pegar(url, pg)  # terceira falha sobe: a busca fica marcada como incompleta


def _varrer(pg, valores_quartos, todos, max_paginas, modo, tipo_imovel, preco_max) -> bool:
    """Percorre as páginas de cada busca enchendo `todos`; devolve se chegou ao fim de todas."""
    completa = True
    bloqueado = False
    for quartos in valores_quartos:
        if bloqueado:
            completa = False
            break
        chegou_ao_fim = False
        for pagina in range(1, max_paginas + 1):
            try:
                html = _pegar_com_retentativa(build_url(
                    pagina, modo=modo, tipo_imovel=tipo_imovel,
                    preco_max=int(preco_max * MARGEM_PRECO_URL), quartos=quartos), pg)
            except Bloqueado:
                bloqueado = True
                break
            except Exception:
                break
            anuncios = _parse_pagina(html)
            if not anuncios:
                chegou_ao_fim = True
                break
            novos = [a for a in anuncios if a["id"] not in todos]
            if not novos:
                chegou_ao_fim = True  # site repetindo a última página
                break
            for a in novos:
                todos[a["id"]] = a
            time.sleep(PAUSA_ENTRE_PAGINAS)
        completa = completa and chegou_ao_fim
    return completa


def buscar_anuncios(
    preco_max: int, quartos_min: int, max_paginas: int = 400,
    modo: str = "aluguel", tipo_imovel: str = "casa",
) -> list[dict]:
    global ULTIMA_BUSCA_COMPLETA, MOTIVO_INCOMPLETA
    MOTIVO_INCOMPLETA = ""
    # lote não tem quarto; casa: uma busca por valor de quartos (o filtro do site é exato)
    valores_quartos = [None] if tipo_imovel == "lote" or quartos_min <= 0 else list(range(max(quartos_min, 1), 6))
    todos = {}
    completa = True
    if em_espera():
        print(f"[{SITE}] em espera por bloqueio anti-robô até {estado_bloqueio().get('proxima')} — busca não feita.")
        ULTIMA_BUSCA_COMPLETA = False
        return []
    try:
        with _navegador() as pg:
            completa = _varrer(pg, valores_quartos, todos, max_paginas, modo, tipo_imovel, preco_max)
    except Exception as erro:  # sem sessão gráfica, navegador não abriu...
        MOTIVO_INCOMPLETA = "sem_tela" if isinstance(erro, SemTela) else "navegador"
        print(f"[{SITE}] não consegui abrir o navegador ({type(erro).__name__}: {str(erro)[:160]}) — busca incompleta.")
        completa = False
    ULTIMA_BUSCA_COMPLETA = completa
    todos = list(todos.values())

    # lote não tem quarto — o filtro de quartos_min só vale pra casa.
    return [
        a for a in todos
        if a["preco_num"] and a["preco_num"] <= preco_max
        and (tipo_imovel == "lote" or (a["quartos"] and int(a["quartos"]) >= quartos_min))
    ]


# Aba reaproveitada por buscar_detalhe enquanto sessao_detalhes() está aberta — sem isso
# cada anúncio abriria (e fecharia) uma janela do navegador.
_PG_SESSAO = None
_SEM_NAVEGADOR = False


@contextmanager
def sessao_detalhes():
    global _PG_SESSAO, _SEM_NAVEGADOR, MOTIVO_INCOMPLETA
    if em_espera():
        yield
        return
    try:
        ctx = _navegador()
        _PG_SESSAO = ctx.__enter__()
    except Exception as erro:
        MOTIVO_INCOMPLETA = MOTIVO_INCOMPLETA or ("sem_tela" if isinstance(erro, SemTela) else "navegador")
        print(f"[{SITE}] não consegui abrir o navegador ({type(erro).__name__}: {str(erro)[:160]}) — páginas de anúncio ficam para depois.")
        _SEM_NAVEGADOR = True
        try:
            yield
        finally:
            _SEM_NAVEGADOR = False
        return
    try:
        yield
    finally:
        _PG_SESSAO = None
        ctx.__exit__(None, None, None)


def sessao_de(modulo):
    """`with sessao_de(modulo):` em volta de várias chamadas de modulo.buscar_detalhe — só o
    DF Imóveis precisa (mantém um navegador aberto); pros outros é um bloco vazio."""
    from contextlib import nullcontext
    return getattr(modulo, "sessao_detalhes", nullcontext)()


def buscar_detalhe(link: str) -> dict:
    if em_espera() or _SEM_NAVEGADOR:
        return {"fotos": [], "descricao": "", "bloqueado": True}
    try:
        html = _pegar(link, _PG_SESSAO)
    except Bloqueado:
        return {"fotos": [], "descricao": "", "bloqueado": True}
    except Exception:
        return {"fotos": [], "descricao": "", "bloqueado": False}

    return _parse_detalhe(html)


def _parse_detalhe(html: str) -> dict:
    """Fotos, descrição e condomínio do HTML de uma página de anúncio (também usado por
    procurador/jobs/importar_dfimoveis.py, com páginas salvas pelo usuário no navegador dele)."""
    cond = re.search(r'id="valorCondominio"[^>]*value="([^"]*)"', html)
    condominio = None
    if cond is not None:
        valor = re.sub(r"[^\d,]", "", cond.group(1)).split(",")[0]
        condominio = int(valor) if valor else 0

    fotos = list(dict.fromkeys(re.findall(r"https://img\.dfimoveis\.com\.br/fotos/\d+/[a-f0-9]+\.webp", html)))

    desc_match = re.search(r'id="descricaoDoImovel"[^>]*value="([^"]*)"', html)
    descricao = ""
    if desc_match:
        # uma linha por bloco: os filtros de texto trabalham por frase
        descricao = BeautifulSoup(desc_match.group(1), "lxml").get_text("\n", strip=True)

    return {"fotos": fotos, "descricao": descricao, "bloqueado": False, "condominio": condominio}

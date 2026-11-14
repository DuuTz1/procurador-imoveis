"""Procurador de imóveis: busca casas para alugar no DF em vários sites."""
import os
import time
from datetime import datetime, timedelta

from procurador.portais import dfimoveis_scraper
from procurador.portais import invicta_scraper
from procurador.portais import olx_scraper
from procurador.portais import quintoandar_scraper
from procurador.portais import zap_scraper
from procurador.portais import wimoveis_scraper
from procurador.portais import chavesnamao_scraper
from procurador.portais import netimoveis_scraper
from procurador.nucleo import cidades
from procurador.nucleo import config as config_mod
from procurador.nucleo.bloqueio import trava_portal, trava_scan
from procurador.nucleo.store import carregar_ids_existentes, carregar_todos, salvar_todos, salvar_um
from procurador.web.gerar_pagina import gerar as gerar_pagina
from procurador.nucleo.filtros import motivo_exclusao
from procurador.nucleo.condominio import registrar_tentativa
from procurador.nucleo import execucoes
from procurador.jobs import verificar_paginas
from procurador.nucleo import caminhos

CONFIG = config_mod.carregar()
PRECO_MAX = CONFIG["preco_max"]
QUARTOS_MIN = CONFIG["quartos_min"]

# Quantas buscas seguidas um anúncio precisa sumir da lista do site pra eu marcar
# como removido — mais que 1 pra não confundir com uma instabilidade pontual do site.
LIMITE_AUSENTE = 2

# sites cuja busca levantou exceção nesta execução (vira status de falha no systemd)
FALHAS: list[str] = []

CAMINHO_CSV = caminhos.arquivo("anuncios.csv")


def salvar_novos(anuncios, ids_existentes):
    # dedup também dentro do próprio lote: a listagem às vezes repete o mesmo
    # anúncio em duas páginas (a lista anda enquanto é paginada)
    novos = list({(a["site"], a["id"]): a for a in anuncios
                  if (a["site"], a["id"]) not in ids_existentes}.values())
    for a in novos:
        a["imagens"] = [a["imagem"]] if a.get("imagem") else []
        a["excluido"] = motivo_exclusao(
            a["titulo"], link=a["link"], cidade=a.get("cidade", ""),
            exigir_imovel_inteiro=CONFIG["exigir_imovel_inteiro"],
            exigir_aceita_pet=CONFIG["exigir_aceita_pet"],
        )
        a["detalhe_ok"] = ""
        salvar_um(CAMINHO_CSV, a)
    return novos


PAGINAS_POR_BUSCA = 40      # anúncios ativos cuja página é conferida ao fim de cada busca
PAGINAS_OLX_POR_BUSCA = 6   # ...dos quais, no máximo, do OLX (bloqueia rápido)
MOTIVO_PRECO = "acima do preço (aluguel + condomínio)"
DIAS_RELER_CONDOMINIO = 3  # de quanto em quanto tempo reler o condomínio de quem está oculto por ele
# exclusões decididas só por dado do card + configuração: são reavaliadas a cada busca
# (as de texto — pet / parte do imóvel — dependem da descrição e não entram aqui)
MOTIVOS_REAVALIAVEIS = {"", MOTIVO_PRECO, "cidade fora do que interessa", "não é casa",
                        "anúncio de propaganda (não descreve um imóvel)"}


def _inteiro(valor) -> int | None:
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def atualizar_existentes(anuncios) -> dict:
    """Traz pra base o que mudou no portal em anúncio que já conhecíamos, e reavalia as
    exclusões que só dependem do card e da configuração.

    Antes o anúncio era gravado uma vez e nunca mais atualizado: aluguel que baixava
    continuava oculto por "acima do preço", aluguel que subia continuava exibido com o
    valor antigo, e subir o teto no config.json não trazia de volta quem tinha sido
    cortado pelo teto anterior."""
    por_chave = {(a["site"], a["id"]): a for a in anuncios}
    todos = carregar_todos(CAMINHO_CSV)
    resumo = {"precos_atualizados": 0, "reexibidos": 0, "ocultados": 0, "outros_campos": 0}
    mudou = False
    for r in todos:
        a = por_chave.get((r["site"], r["id"]))
        if not a:
            continue
        # --- preço: o card traz o aluguel; o total guardado é aluguel + condomínio confirmado
        novo = _inteiro(a.get("preco_num"))
        atual = _inteiro(r.get("preco_aluguel") or r.get("preco_num"))
        if novo and novo != atual:
            cond = _inteiro(r.get("condominio")) or 0
            # guarda o total de antes: a página mostra "baixou de R$ X" (só mudança do
            # aluguel no portal conta; ajuste de condomínio lido depois não passa por aqui)
            if _inteiro(r.get("preco_num")):
                r["preco_anterior"] = str(_inteiro(r.get("preco_num")))
                r["preco_mudou_em"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            if r.get("preco_aluguel"):
                r["preco_aluguel"] = str(novo)
            r["preco_num"] = str(novo + cond)
            r["preco"] = f"R$ {novo + cond:,}".replace(",", ".")
            resumo["precos_atualizados"] += 1
            mudou = True
        # --- título / quartos / área / link (o Chaves na Mão põe o preço no endereço: quando
        # o aluguel muda, o link antigo vira uma página vazia e o detalhe nunca mais carrega)
        for campo in ("titulo", "quartos", "area_m2", "link"):
            valor = str(a.get(campo) or "").strip()
            if valor and not valor.startswith("?") and valor != (r.get(campo) or "").strip():
                r[campo] = valor
                resumo["outros_campos"] += 1
                mudou = True
        # --- cidade: só se a guardada ainda é a do card (a página do anúncio às vezes
        # corrige a cidade — OLX, "Setor Leste" — e essa correção não pode ser desfeita)
        loc = (a.get("localizacao") or "").strip()
        if (loc and loc != r.get("localizacao") and r.get("localizacao") != r.get("cidade")
                and cidades.extrair(r["site"], r.get("localizacao", "")) == r.get("cidade")):
            r["localizacao"], r["cidade"] = loc, a.get("cidade") or cidades.extrair(r["site"], loc)
            resumo["outros_campos"] += 1
            mudou = True
        # --- oculto só por causa do condomínio (o aluguel sozinho cabe no teto) e ainda no ar:
        # relê a página de tempos em tempos — o anunciante corrige o condomínio (OLX
        # 1549848893: era R$ 3.000, virou R$ 0) e o anúncio ficava oculto pra sempre
        aluguel = _inteiro(r.get("preco_aluguel"))
        if (r.get("excluido") == MOTIVO_PRECO and r.get("detalhe_ok") == "1" and aluguel and aluguel <= PRECO_MAX):
            agora = datetime.now()
            proxima = r.get("condominio_proxima") or ""
            try:
                vencido = not proxima or agora >= datetime.strptime(proxima, "%Y-%m-%d %H:%M")
            except ValueError:
                vencido = True
            if vencido:
                r["detalhe_ok"] = ""
                r["condominio_proxima"] = (agora + timedelta(days=DIAS_RELER_CONDOMINIO)).strftime("%Y-%m-%d %H:%M")
                resumo["condominio_a_reler"] = resumo.get("condominio_a_reler", 0) + 1
                mudou = True
        # --- reavalia a exclusão (título, link, cidade, preço x teto de hoje)
        if r.get("excluido", "") in MOTIVOS_REAVALIAVEIS:
            motivo = motivo_exclusao(
                r["titulo"], link=r["link"], cidade=r.get("cidade", ""),
                exigir_imovel_inteiro=CONFIG["exigir_imovel_inteiro"],
                exigir_aceita_pet=CONFIG["exigir_aceita_pet"],
                preco_num=r.get("preco_num") or 0, preco_max=PRECO_MAX)
            if motivo != r.get("excluido", ""):
                if r.get("excluido") and not motivo:
                    # volta a ser exibido; os filtros de texto precisam (re)ver a descrição
                    r["detalhe_ok"] = ""
                    resumo["reexibidos"] += 1
                elif not r.get("excluido"):
                    resumo["ocultados"] += 1
                r["excluido"] = motivo
                mudou = True
    if mudou:
        salvar_todos(CAMINHO_CSV, todos)
        site = anuncios[0]["site"] if anuncios else ""
        print(f"[{site}] anúncios já conhecidos: {resumo['precos_atualizados']} preço(s) atualizado(s), "
              f"{resumo['reexibidos']} voltaram a ser exibidos, {resumo['ocultados']} saíram.")
    return resumo


def completar_fotos(site: str, buscar_detalhe_fn, limite: int, apenas: set | None = None):
    """Completa a galeria de fotos e a descrição de anúncios pendentes desse
    site, até o limite ou até o site bloquear as visitas (o que vier primeiro).

    Prioriza o mais antigo pendente primeiro (não o mais novo) — assim todo
    anúncio eventualmente tem a descrição completa checada pelos filtros
    (pet / imóvel inteiro), em vez do backlog nunca furar a fila porque
    anúncio novo sempre passa na frente."""
    todos = carregar_todos(CAMINHO_CSV)
    pendentes = [
        r for r in todos
        if r.get("site") == site and r.get("excluido", "") in ("", MOTIVO_PRECO) and r.get("detalhe_ok") != "1"
        and (apenas is None or r["id"] in apenas)  # importação manual: só os ids com página salva
    ]
    pendentes.sort(key=lambda r: r.get("encontrado_em", ""))

    enriquecidos = 0
    falhos = 0
    bloqueado = False
    for r in pendentes[:limite]:
        detalhe = buscar_detalhe_fn(r["link"])
        if detalhe["bloqueado"]:
            bloqueado = True
            break
        if not detalhe["fotos"] and not detalhe["descricao"]:
            # a página não carregou (timeout/erro/layout novo): NÃO dá pra dizer que o anúncio
            # foi checado — os filtros de pet/parte do imóvel/condomínio dependem da descrição.
            # Continua pendente e é tentado de novo na próxima execução.
            falhos += 1
            if site != "QuintoAndar":
                registrar_tentativa(r, detalhe)  # FALHA_EXTRACAO (nunca vira condomínio 0)
            continue
        if detalhe["fotos"]:
            r["imagens"] = "|".join(detalhe["fotos"])
        if detalhe.get("cidade") and detalhe["cidade"] != r.get("cidade"):
            r["localizacao"] = detalhe["cidade"]  # bairro do card era do anunciante, não do imóvel — descarta
            r["cidade"] = detalhe["cidade"]
        r["cidade"] = cidades.refinar_cidade(r.get("cidade", ""), r.get("localizacao", ""), detalhe["descricao"])
        # QuintoAndar já vem com o custo total. Nos demais, sem valor de condomínio no
        # texto NÃO é "condomínio 0": o campo fica em branco (não confirmado), a página
        # sinaliza que o total é pendente e o backfill tenta de novo depois.
        if site != "QuintoAndar":
            registrar_tentativa(r, detalhe)
        r["excluido"] = motivo_exclusao(
            r["titulo"], detalhe["descricao"], link=r["link"], cidade=r.get("cidade", ""),
            exigir_imovel_inteiro=CONFIG["exigir_imovel_inteiro"],
            exigir_aceita_pet=CONFIG["exigir_aceita_pet"],
            preco_num=r.get("preco_num") or 0, preco_max=PRECO_MAX,
        )
        r["detalhe_ok"] = "1"
        enriquecidos += 1
        time.sleep(0.3)

    salvar_todos(CAMINHO_CSV, todos)

    resumo_detalhe = {"detalhes_ok": enriquecidos, "detalhes_falhos": falhos,
                      "detalhes_pendentes": len(pendentes) - enriquecidos, "detalhe_bloqueado": bloqueado}
    if falhos:
        print(f"[{site}] {falhos} página(s) de anúncio não carregaram — continuam pendentes pra próxima execução.")
    print(f"[{site}] {enriquecidos} anúncio(s) com fotos completas agora.")
    if bloqueado:
        print(f"[{site}] o site começou a bloquear as visitas às páginas de anúncio. "
              f"Parei por aqui — {len(pendentes) - enriquecidos} anúncio(s) ainda vão "
              f"completar as fotos na próxima execução.")
    return resumo_detalhe


def _resumo_csv(site: str) -> dict:
    """Foto do CSV depois da execução: ativos (os que a página exibe) e descartes por motivo."""
    linhas = [r for r in carregar_todos(CAMINHO_CSV) if r.get("site") == site]
    motivos: dict = {}
    for r in linhas:
        if r.get("excluido"):
            motivos[r["excluido"]] = motivos.get(r["excluido"], 0) + 1
    return {"ativos_exibidos": sum(1 for r in linhas if not r.get("excluido")),
            "total_no_csv": len(linhas), "descartes_por_motivo": motivos}


def busca_incompleta(encontrados: int, ativos: int) -> bool:
    """Busca vazia ou com menos da metade dos ativos conhecidos quase sempre é
    bloqueio/timeout no meio da paginação, não metade do mercado sumindo de uma
    vez — visto na prática: OLX devolvendo 0 em execuções isoladas, o que em 2
    seguidas escondia TODOS os anúncios do site como "removidos"."""
    return encontrados == 0 or (ativos >= 6 and encontrados < ativos / 2)


DIAS_CONFIAR_PAGINA_INEXISTENTE = 3


def _pagina_inexistente_recente(r: dict) -> bool:
    if r.get("pagina_status") != "NAO_EXISTE":
        return False
    try:
        visto = datetime.strptime(r.get("pagina_verificada_em") or "", "%Y-%m-%d %H:%M")
    except ValueError:
        return False
    return datetime.now() - visto < timedelta(days=DIAS_CONFIAR_PAGINA_INEXISTENTE)


def atualizar_presenca(site: str, ids_atuais: set, completa: bool = True, confirmada: bool = False):
    """Anúncio que já vimos antes mas sumiu da busca do site (removido, alugado,
    etc.) é marcado como removido depois de LIMITE_AUSENTE buscas seguidas sem
    aparecer — evita esconder por causa de uma instabilidade pontual do site."""
    todos = carregar_todos(CAMINHO_CSV)
    ativos = sum(1 for r in todos if r.get("site") == site and not r.get("excluido"))
    # busca parcial: quem apareceu continua sendo restaurado/zerado, mas quem
    # faltou não conta como ausente — a lista não diz nada sobre ele
    contar_ausencia = True
    estado = "concluida"
    restaurados = 0
    if not completa:
        estado = "incompleta"
        print(f"[{site}] busca parou antes do fim (limite de páginas/erro/bloqueio) — "
              f"não conto ausência dessa vez.")
        contar_ausencia = False
    elif not confirmada and busca_incompleta(len(ids_atuais), ativos):
        # (confirmada = o scraper conferiu o total declarado pelo site; aí pouco/zero
        # resultado é verdade, e sem isso um anúncio que saiu nunca era removido)
        estado = "suspeita"
        print(f"[{site}] busca trouxe só {len(ids_atuais)} anúncio(s) contra {ativos} ativo(s) — "
              f"parece incompleta (bloqueio/instabilidade), não conto ausência dessa vez.")
        contar_ausencia = False
    removidos_agora = 0
    for r in todos:
        if r.get("site") != site:
            continue
        if r["id"] in ids_atuais:
            r["vezes_ausente"] = "0"
            if r.get("excluido") == "anúncio removido" and _pagina_inexistente_recente(r):
                # a busca do portal ainda lista, mas a PÁGINA do anúncio já não existe
                # (procurador/jobs/verificar_paginas.py conferiu há pouco): não restaura
                continue
            if r.get("excluido") == "anúncio removido":
                # voltou a aparecer na busca (o sumiço foi instabilidade do site ou
                # busca incompleta) — sem isso ficava escondido pra sempre
                r["excluido"] = motivo_exclusao(
                    r["titulo"], link=r["link"], cidade=r.get("cidade", ""),
                    exigir_imovel_inteiro=CONFIG["exigir_imovel_inteiro"],
                    exigir_aceita_pet=CONFIG["exigir_aceita_pet"],
                    preco_num=r.get("preco_num") or 0, preco_max=PRECO_MAX,
                )
                # o motivo acima só vê o título; as regras de pet/parte-do-imóvel/condomínio
                # precisam da descrição — volta pra fila do completar_fotos pra rechecar
                r["detalhe_ok"] = ""
                restaurados += 1
            continue
        if not contar_ausencia:
            continue
        vezes = int(r.get("vezes_ausente") or 0) + 1
        r["vezes_ausente"] = str(vezes)
        if vezes >= LIMITE_AUSENTE and not r.get("excluido"):
            r["excluido"] = "anúncio removido"
            removidos_agora += 1

    salvar_todos(CAMINHO_CSV, todos)
    if removidos_agora:
        print(f"[{site}] {removidos_agora} anúncio(s) marcado(s) como removido(s) "
              f"(não aparecem mais na busca do site).")
    return {"estado": estado, "removidos_agora": removidos_agora, "restaurados": restaurados,
            "ativos_antes": ativos}


def processar_site_simples(modulo, limite_fotos: int, checar_presenca: bool = True):
    # OLX e DF Imóveis: um processo por vez no portal (a busca de venda roda em paralelo)
    with trava_portal(modulo.SITE) as livre:
        if not livre:
            print(f"[{modulo.SITE}] a busca de venda ainda está neste portal — pulo ele nesta rodada pra não visitar junto.")
            return None
        return _processar_site_simples(modulo, limite_fotos, checar_presenca)


def _processar_site_simples(modulo, limite_fotos: int, checar_presenca: bool = True):
    """Sites sem proteção anti-robô: busca, salva e completa as fotos, tudo numa tacada.

    Uma exceção num site vira um registro "falha" em execucoes.jsonl e a execução
    segue pros outros sites (antes, um erro num site derrubava todos os seguintes)."""
    cron = execucoes.Cronometro()
    try:
        anuncios = modulo.buscar_anuncios(preco_max=PRECO_MAX, quartos_min=QUARTOS_MIN)
    except Exception as e:  # noqa: BLE001 — queremos registrar qualquer falha e seguir
        print(f"[{modulo.SITE}] FALHA na busca: {type(e).__name__}: {e}")
        FALHAS.append(modulo.SITE)
        execucoes.registrar("aluguel", modulo.SITE, estado="falha", erro=f"{type(e).__name__}: {e}",
                            duracao_s=cron.segundos())
        return None
    print(f"[{modulo.SITE}] {len(anuncios)} anúncios encontrados.")

    ids_existentes = carregar_ids_existentes(CAMINHO_CSV)
    novos = salvar_novos(anuncios, ids_existentes)
    if novos:
        print(f"[{modulo.SITE}] {len(novos)} anúncio(s) novo(s) salvos.")
    atualizar_existentes(anuncios)

    completa = getattr(modulo, "ULTIMA_BUSCA_COMPLETA", True)
    presenca = {}
    if checar_presenca:
        presenca = atualizar_presenca(modulo.SITE, {a["id"] for a in anuncios}, completa=completa,
                                      confirmada=getattr(modulo, "ULTIMA_BUSCA_CONFIRMADA", False))

    with dfimoveis_scraper.sessao_de(modulo):
        detalhe = completar_fotos(modulo.SITE, modulo.buscar_detalhe, limite=limite_fotos)
    if checar_presenca:
        _registrar_site(modulo.SITE, len(anuncios), len({a["id"] for a in anuncios}), len(novos),
                        presenca, detalhe, cron, completa, motivo=getattr(modulo, "MOTIVO_INCOMPLETA", ""))
    return presenca


def _registrar_site(site, encontrados, unicos, novos, presenca, detalhe, cron, completa, motivo=""):
    execucoes.registrar(
        "aluguel", site,
        **({"motivo": motivo} if motivo else {}),  # por que a busca não pôde rodar direito (ex.: sem_tela)
        estado=presenca.get("estado") or ("concluida" if completa else "incompleta"),
        busca_completa=bool(completa), encontrados=encontrados, unicos=unicos,
        duplicados_na_busca=encontrados - unicos, novos=novos,
        removidos_agora=presenca.get("removidos_agora", 0), restaurados=presenca.get("restaurados", 0),
        ativos_antes=presenca.get("ativos_antes"), duracao_s=cron.segundos(),
        **(detalhe or {}), **_resumo_csv(site))


# A busca de venda segura a trava por 26-108 min (17 execuções medidas em 22-28/10; 6 passaram
# de 85 min). Desde 29/10 ela começa às :05 (logo depois deste scan) de 3 em 3 horas, então o
# aluguel da hora seguinte espera no máx. ~55 min; os 100 min sobram pra quando a venda começa
# fora do horário (retomada após desligar o PC, execução manual) e nunca deixam o aluguel ser pulado.
# Só há uma espera por vez: o systemd não reinicia o serviço enquanto ele está "activating".
ESPERA_TRAVA_MIN = 100


def main():
    with trava_scan(esperar_seg=ESPERA_TRAVA_MIN * 60) as obtida:
        if not obtida:
            print("Já tem uma busca rodando agora (provavelmente o job de completar "
                  "o OLX) — pulando esta execução pra não mexer no CSV ao mesmo tempo.")
            return
        _main()


def reavaliar_teto() -> int:
    """Subiu o teto na configuração: volta a exibir quem estava oculto só por preço e agora
    cabe — inclusive de portal cuja busca não devolveu o anúncio nesta rodada (DF Imóveis
    bloqueado: atualizar_existentes só enxerga o que a busca trouxe, e esses ficavam ocultos)."""
    todos = carregar_todos(CAMINHO_CSV)
    voltaram = 0
    for r in todos:
        if r.get("excluido") != MOTIVO_PRECO or int(r.get("vezes_ausente") or 0) >= LIMITE_AUSENTE:
            continue
        motivo = motivo_exclusao(
            r["titulo"], link=r["link"], cidade=r.get("cidade", ""),
            exigir_imovel_inteiro=CONFIG["exigir_imovel_inteiro"], exigir_aceita_pet=CONFIG["exigir_aceita_pet"],
            preco_num=r.get("preco_num") or 0, preco_max=PRECO_MAX)
        if motivo != MOTIVO_PRECO:
            r["excluido"] = motivo
            if not motivo:
                r["detalhe_ok"] = ""  # os filtros de texto precisam (re)ver a descrição
            voltaram += 1
    if voltaram:
        salvar_todos(CAMINHO_CSV, todos)
        print(f"{voltaram} anúncio(s) que estavam ocultos só por preço cabem no teto atual e foram reavaliados.")
    return voltaram


def _buscar_olx():
    # --- OLX (precisa de navegador; bloqueia rápido, então vai aos poucos) ---
    try:
        cron_olx = execucoes.Cronometro()
        with olx_scraper.abrir_navegador() as pagina_browser:
            anuncios_olx = olx_scraper.buscar_anuncios(
                pagina_browser, preco_max=PRECO_MAX, quartos_min=QUARTOS_MIN)
            print(f"[OLX] {len(anuncios_olx)} anúncios encontrados.")

            ids_existentes = carregar_ids_existentes(CAMINHO_CSV)
            novos_olx = salvar_novos(anuncios_olx, ids_existentes)
            if novos_olx:
                print(f"[OLX] {len(novos_olx)} anúncio(s) novo(s) salvos.")
            atualizar_existentes(anuncios_olx)

            presenca_olx = atualizar_presenca(olx_scraper.SITE, {a["id"] for a in anuncios_olx},
                                              completa=olx_scraper.ULTIMA_BUSCA_COMPLETA)

            detalhe_olx = completar_fotos(
                olx_scraper.SITE, lambda link: olx_scraper.buscar_detalhe(pagina_browser, link),
                limite=60,
            )
            _registrar_site(olx_scraper.SITE, len(anuncios_olx), len({a["id"] for a in anuncios_olx}),
                            len(novos_olx), presenca_olx, detalhe_olx, cron_olx, olx_scraper.ULTIMA_BUSCA_COMPLETA)
    except Exception as e:  # noqa: BLE001 — falha no OLX não pode impedir os outros sites
        print(f"[OLX] FALHA: {type(e).__name__}: {e}")
        FALHAS.append("OLX")
        execucoes.registrar("aluguel", "OLX", estado="falha", erro=f"{type(e).__name__}: {e}",
                            duracao_s=cron_olx.segundos())


def _main():
    print(f"Buscando casas para alugar no DF (até R$ {PRECO_MAX}, {QUARTOS_MIN}+ quartos)...\n")

    with trava_portal(olx_scraper.SITE) as livre:
        if livre:
            _buscar_olx()
        else:
            print("[OLX] a busca de venda ainda está no OLX — pulo o OLX nesta rodada pra não visitar junto.")

    # --- Sites sem proteção anti-robô, sem precisar de navegador ---
    print()
    processar_site_simples(dfimoveis_scraper, limite_fotos=150)
    print()
    processar_site_simples(invicta_scraper, limite_fotos=50)
    print()
    # QuintoAndar: buscar_anuncios só devolve os ids NOVOS, então a presença usa a
    # lista completa do que está no ar (ULTIMOS_IDS_NO_AR), não o resultado.
    cron_qa = execucoes.Cronometro()
    processar_site_simples(quintoandar_scraper, limite_fotos=350, checar_presenca=False)
    presenca_qa = atualizar_presenca(quintoandar_scraper.SITE, quintoandar_scraper.ULTIMOS_IDS_NO_AR,
                                     completa=quintoandar_scraper.ULTIMA_BUSCA_COMPLETA)
    _registrar_site(quintoandar_scraper.SITE, len(quintoandar_scraper.ULTIMOS_IDS_NO_AR),
                    len(quintoandar_scraper.ULTIMOS_IDS_NO_AR), 0, presenca_qa, None, cron_qa,
                    quintoandar_scraper.ULTIMA_BUSCA_COMPLETA)
    print()
    # ZAP e WImóveis: têm proteção Cloudflare forte, mas o próprio scraper já
    # contorna isso abrindo um contexto de navegador novo a cada página/anúncio
    # (ver procurador/portais/cloudflare_forte.py) — por isso encaixam no mesmo padrão "simples"
    # daqui, mesmo tendo anti-robô.
    processar_site_simples(zap_scraper, limite_fotos=25)
    print()
    processar_site_simples(wimoveis_scraper, limite_fotos=25)
    print()
    # Chaves na Mão: sem proteção nenhuma (nem Cloudflare), HTTP puro — mais
    # barato que os outros, dá pra completar bem mais anúncio por execução.
    processar_site_simples(chavesnamao_scraper, limite_fotos=100)
    print()
    # Netimóveis: sem Cloudflare, mas é React (precisa de navegador) — e o
    # inventário de casas no DF é pequeno, então o limite alto não custa nada.
    processar_site_simples(netimoveis_scraper, limite_fotos=25)

    reavaliar_teto()

    # confere se a página de um lote de anúncios ativos ainda existe no portal
    try:
        print()
        verificar_paginas.rodada(CAMINHO_CSV, limite=PAGINAS_POR_BUSCA, limite_olx=PAGINAS_OLX_POR_BUSCA,
                                 fontes_puladas=verificar_paginas.fontes_em_espera())
    except Exception as e:  # noqa: BLE001 — a verificação é acessória: não pode derrubar a busca
        print(f"[páginas] verificação não rodou: {type(e).__name__}: {e}")

    caminho_pagina = gerar_pagina()
    if caminho_pagina:
        print(f"\nPágina atualizada: {caminho_pagina}")
        print("Veja em: http://localhost:8001/anuncios.html")

    try:  # aviso no Telegram dos anúncios novos (se configurado em notificacoes.json)
        from procurador.jobs import notificar
        notificar.avisar_novos(CAMINHO_CSV)
    except Exception as e:  # noqa: BLE001 — aviso é acessório: não pode derrubar a busca
        print(f"[aviso] não rodou: {type(e).__name__}: {e}")

    if FALHAS:
        print(f"\nFALHA em: {', '.join(FALHAS)} (detalhes em execucoes.jsonl).")
        raise SystemExit(1)


if __name__ == "__main__":
    main()

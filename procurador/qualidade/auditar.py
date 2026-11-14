"""Diagnóstico de cobertura: responde "por que esse imóvel não apareceu?" sem
acessar nenhum site (só lê CSVs, execucoes.jsonl e o HTML gerado).

    ./.venv/bin/python -m procurador.qualidade.auditar anuncio <url|id>        # onde o anúncio está no pipeline
    ./.venv/bin/python -m procurador.qualidade.auditar regiao "gama leste"     # tudo que a base sabe da região, por site/estado
    ./.venv/bin/python -m procurador.qualidade.auditar execucoes [site]        # histórico por portal + anomalias
    ./.venv/bin/python -m procurador.qualidade.auditar consistencia            # CSV x HTML (o que é elegível aparece na página?)
    ./.venv/bin/python -m procurador.qualidade.auditar consistencia --espera-min 90   # espera até 90 min por uma busca em andamento
    ./.venv/bin/python -m procurador.qualidade.auditar consistencia --sem-esperar     # não espera: se tem busca rodando, avisa e sai
    ./.venv/bin/python -m procurador.qualidade.auditar tudo                    # consistência + execuções, numa leitura só sob a trava

Limite conhecido: a base só guarda o que foi PERSISTIDO. Um anúncio que a busca
nunca trouxe não deixa rastro — aparece aqui como "nunca persistido" (a partir do
execucoes.jsonl dá pra ver se a busca daquele portal foi completa, mas não a lista
de ids que ela devolveu). Pra provar ausência no portal, compare com a página
de resultados do site (ver README, seção de auditoria).

Consistência e sincronização: as buscas gravam o CSV várias vezes e só regeneram a
página no fim, tudo dentro da trava dos jobs (bloqueio.trava_scan). Comparar CSV e
HTML no meio de uma busca acusa divergências que não existem; por isso o modo
`consistencia` só compara segurando essa mesma trava (espera até ESPERA_PADRAO_MIN,
ou --espera-min N, ou a variável AUDITAR_ESPERA_MIN). Códigos de saída:
    0 = consistente (confirmado sob a trava)   1 = divergência confirmada sob a trava
    2 = auditoria NÃO executada (trava não obtida: não dá pra afirmar nada)
    3 = erro durante a auditoria (a trava é liberada mesmo assim)
Limite: só ficam sincronizados os processos que usam a trava (todas as buscas, jobs de
completar e backfills). Rodar `python -m procurador.web.gerar_pagina` na mão, fora da trava, pode
ainda produzir uma página de outro momento.

O modo `tudo` (aceita as mesmas opções e devolve os mesmos códigos) faz a consistência
e o histórico de execuções dentro de UMA aquisição da trava. Sem a trava, não compara
CSV x HTML e mostra o histórico marcado como não sincronizado (a busca em andamento
pode estar registrada só em parte) — nada disso conta como defeito confirmado.
"""
import json
import os
import re
import statistics
import sys
from collections import Counter

from procurador.nucleo import bloqueio
from procurador.nucleo import execucoes
from procurador.nucleo import filtros
from procurador.nucleo import filtros_venda
from procurador.nucleo import config as config_mod
from procurador.nucleo.store import carregar_todos
from procurador.nucleo import caminhos

DIR = caminhos.pasta_dados()
# Quanto o modo consistencia espera, por padrão, uma busca em andamento soltar a trava.
ESPERA_PADRAO_MIN = 30
INTERVALO_TRAVA_SEG = 5
OK, DIVERGENCIA, NAO_EXECUTADA, ERRO = 0, 1, 2, 3
BASES = {
    "aluguel": (os.path.join(DIR, "anuncios.csv"), os.path.join(DIR, "anuncios.html")),
    "venda": (os.path.join(DIR, "anuncios_venda.csv"), os.path.join(DIR, "anuncios_venda.html")),
}


def _norm(t: str) -> str:
    return filtros._normalizar(t or "")


def ids_no_html(caminho_html: str) -> set[str] | None:
    if not os.path.exists(caminho_html):
        return None
    with open(caminho_html, encoding="utf-8") as f:
        m = re.search(r'<script id="dados" type="application/json">(.*?)</script>', f.read(), re.S)
    if not m:
        return None
    # _json_no_html escapa "<" e afins como \uXXXX, que o json.loads entende
    # o mesmo imóvel em vários portais vira um card só: os outros anúncios do grupo vão em "o"
    dados = json.loads(m.group(1))
    return {d["i"] for d in dados} | {o["i"] for d in dados for o in d.get("o", [])}


def estagio(r: dict, modo: str, no_html: set[str] | None) -> tuple[str, str]:
    """(estágio, explicação) — em que ponto do pipeline o anúncio está."""
    chave = f"{r['site']}:{r['id']}"
    if r.get("excluido"):
        motivo = r["excluido"]
        if motivo == "anúncio removido":
            return "REMOVIDO", (f"sumiu da busca do portal {r.get('vezes_ausente') or '?'} vez(es) seguida(s) "
                                f"(busca completa) — volta sozinho se reaparecer")
        return "DESCARTADO", f"filtro: {motivo}"
    if no_html is None:
        return "PERSISTIDO", "no CSV e elegível; não consegui ler o HTML pra confirmar que está na página"
    if chave in no_html:
        return "EXIBIDO", "no CSV e presente na página"
    return "PERSISTIDO_NAO_EXIBIDO", "ELEGÍVEL no CSV mas ausente da página — regenerar a página ou bug no gerador"


def refiltrar(r: dict, modo: str) -> str:
    """Motivo que a regra ATUAL daria (só título/link/cidade/preço — a descrição não é guardada)."""
    if modo == "aluguel":
        cfg = config_mod.carregar()
        return filtros.motivo_exclusao(
            r["titulo"], link=r["link"], cidade=r.get("cidade", ""),
            exigir_imovel_inteiro=cfg["exigir_imovel_inteiro"], exigir_aceita_pet=cfg["exigir_aceita_pet"],
            preco_num=float(r.get("preco_num") or 0), preco_max=cfg["preco_max"])
    return filtros_venda.motivo_exclusao(r["titulo"], r.get("tipo_imovel") or "casa", link=r["link"])


def cmd_anuncio(consulta: str):
    achou = False
    for modo, (csv_, html_) in BASES.items():
        no_html = ids_no_html(html_)
        for r in carregar_todos(csv_):
            if consulta == r["id"] or consulta.rstrip("/") in r["link"] or (len(consulta) > 6 and r["id"] in consulta):
                achou = True
                est, expl = estagio(r, modo, no_html)
                print(f"[{modo}] {r['site']} · id {r['id']}\n  {r['titulo'][:90]}\n  {r['link']}")
                print(f"  preço {r['preco']} (num {r.get('preco_num')}; aluguel {r.get('preco_aluguel') or '-'}; "
                      f"condomínio {r.get('condominio') or '-'}) · {r['quartos']}q · {r['localizacao']} → cidade '{r['cidade']}'")
                print(f"  encontrado em {r.get('encontrado_em')} · detalhe_ok={r.get('detalhe_ok') or '0'} · ausente={r.get('vezes_ausente') or 0}")
                print(f"  ESTÁGIO: {est} — {expl}")
                agora = refiltrar(r, modo)
                if agora and agora != r.get("excluido"):
                    print(f"  ATENÇÃO: a regra atual (título/link/cidade/preço) descartaria por: {agora}")
                if not r.get("excluido") and modo == "aluguel" and not r.get("condominio"):
                    print("  ATENÇÃO: condomínio ainda não checado — o preço mostrado pode ser só o aluguel")
                print()
    if not achou:
        print(f"'{consulta}' NÃO está em nenhum CSV: a busca nunca trouxe esse anúncio (ou ele não passou pelo filtro de "
              f"URL do portal: preço/quartos). Confira no execucoes.jsonl se a busca daquele portal foi 'concluida'.")


def cmd_regiao(texto: str):
    alvo = _norm(texto)
    termos = alvo.split()
    for modo, (csv_, html_) in BASES.items():
        no_html = ids_no_html(html_)
        achados = [r for r in carregar_todos(csv_)
                   if all(t in _norm(f"{r['cidade']} {r['localizacao']}") for t in termos)]
        print(f"== {modo}: {len(achados)} registro(s) cujo local contém {termos}")
        tab = Counter((r["site"], estagio(r, modo, no_html)[0]) for r in achados)
        for (site, est), n in sorted(tab.items()):
            print(f"   {site:16} {est:24} {n}")
        for r in achados:
            if estagio(r, modo, no_html)[0] in ("EXIBIDO", "PERSISTIDO_NAO_EXIBIDO"):
                print(f"   · {r['site']} {r['id']} {r['preco']} {r['localizacao']}")
        print()
    print("Obs.: só enxerga o que foi persistido. 'Gama' no título/descrição NÃO entra: só cidade/localização.")


def cmd_execucoes(site_filtro: str | None = None):
    regs = execucoes.carregar()
    if not regs:
        print("execucoes.jsonl ainda não existe — aparece após a próxima busca (procurador/jobs/aluguel.py / procurador/jobs/venda.py).")
        return
    por_site: dict = {}
    for r in regs:
        if r.get("modo") == "aluguel" and (not site_filtro or _norm(site_filtro) in _norm(r["site"])):
            por_site.setdefault(r["site"], []).append(r)
    for site, rs in sorted(por_site.items()):
        print(f"== {site} ({len(rs)} execução(ões) registradas)")
        for r in rs[-6:]:
            print(f"   {r['quando']} {r['run_id'][-6:]} estado={r.get('estado'):10} encontrados={r.get('encontrados','-'):>4} "
                  f"novos={r.get('novos','-'):>3} removidos={r.get('removidos_agora','-'):>2} "
                  f"ativos_exibidos={r.get('ativos_exibidos','-'):>4} {r.get('duracao_s','-')}s"
                  + (f" ERRO={r['erro']}" if r.get("erro") else ""))
        boas = [r["encontrados"] for r in rs[:-1] if r.get("estado") == "concluida" and r.get("encontrados")]
        ult = rs[-1]
        if len(boas) >= 3 and ult.get("encontrados") is not None and ult["encontrados"] < 0.5 * statistics.median(boas):
            print(f"   ⚠ ANOMALIA: última trouxe {ult['encontrados']}, mediana das buscas concluídas é {statistics.median(boas):.0f}")
        if ult.get("estado") in ("falha", "suspeita", "incompleta"):
            print(f"   ⚠ última execução: {ult['estado']}")
        seguidas = 0
        for r in reversed(rs):
            if r.get("estado") == "concluida":
                break
            seguidas += 1
        if seguidas >= 3:
            print(f"   ⚠ {seguidas} execuções seguidas sem busca concluída — os anúncios desse portal não estão sendo reconfirmados")
        print()


def cmd_consistencia() -> int:
    problemas = 0
    for modo, (csv_, html_) in BASES.items():
        linhas = carregar_todos(csv_)
        elegiveis = {f"{r['site']}:{r['id']}" for r in linhas if not r.get("excluido")}
        no_html = ids_no_html(html_)
        if no_html is None:
            print(f"[{modo}] não consegui ler o HTML ({html_}) — gere a página primeiro.")
            problemas += 1
            continue
        faltam = elegiveis - no_html
        sobram = no_html - elegiveis
        chaves = Counter((r["site"], r["id"]) for r in linhas)
        dup = [k for k, n in chaves.items() if n > 1]
        print(f"[{modo}] CSV: {len(linhas)} linhas, {len(elegiveis)} elegíveis · HTML: {len(no_html)} cards · "
              f"elegíveis fora do HTML: {len(faltam)} · cards sem linha elegível: {len(sobram)} · (site,id) repetidos no CSV: {len(dup)}")
        for x in list(faltam)[:5] + list(sobram)[:5]:
            print("     ", x)
        problemas += len(faltam) + len(sobram) + len(dup)
    return problemas


class _ErroNaAuditoria(Exception):
    """Erro DENTRO da auditoria (trava já obtida) — diferente de não conseguir a trava."""


def _com_trava(esperar_seg: float, tarefa):
    """Roda `tarefa()` segurando a trava dos jobs; None se ela não foi obtida no prazo.
    Uma única aquisição por chamada (nada aqui dentro pega a trava de novo — no mesmo
    processo isso esperaria por si mesmo até o timeout). A trava é liberada ao sair do
    `with`, inclusive se a tarefa levantar exceção."""
    with bloqueio.trava_scan(esperar_seg=esperar_seg, intervalo_seg=INTERVALO_TRAVA_SEG, base="todas") as obtida:
        if not obtida:
            return None
        try:
            return tarefa()
        except Exception as erro:
            raise _ErroNaAuditoria(f"{type(erro).__name__}: {erro}") from erro


def _execucoes_sem_trava(site_filtro=None) -> None:
    """Histórico lido sem a trava: informativo, nunca um defeito confirmado."""
    print("\nHISTÓRICO DE EXECUÇÕES (NÃO SINCRONIZADO — lido sem a trava; a busca em andamento pode "
          "aparecer só em parte, então os avisos abaixo podem ser transitórios):\n")
    try:
        cmd_execucoes(site_filtro)
    except Exception as erro:
        print(f"(não consegui ler o histórico: {type(erro).__name__}: {erro})")


def consistencia_sincronizada(espera_seg: float, bloqueante: bool = True, com_execucoes: bool = False) -> int:
    """CSV x HTML só a partir de um estado estável (nenhuma busca no meio do caminho).
    com_execucoes=True é o modo `tudo`: o histórico entra na MESMA aquisição da trava."""
    def tarefa():
        problemas = cmd_consistencia()
        if com_execucoes:
            print()
            cmd_execucoes()
        return problemas

    try:
        problemas = _com_trava(0, tarefa)
        if problemas is None:
            if not bloqueante:
                print("AUDITORIA NÃO EXECUTADA: há uma busca ou job em andamento (trava .scan.lock ocupada). "
                      "CSV e página podem ser de momentos diferentes, então nada foi comparado. "
                      "Rode de novo quando terminar, ou sem --sem-esperar pra aguardar.")
                if com_execucoes:
                    _execucoes_sem_trava()
                return NAO_EXECUTADA
            print(f"Busca ou job em andamento (trava .scan.lock ocupada) — aguardando até "
                  f"{espera_seg / 60:g} min pra comparar um estado estável...", flush=True)
            problemas = _com_trava(espera_seg, tarefa)
            if problemas is None:
                print(f"AUDITORIA NÃO EXECUTADA: a trava não foi liberada em {espera_seg / 60:g} min. "
                      "Nenhuma divergência foi avaliada (comparar agora misturaria dados de momentos "
                      "diferentes). Rode de novo depois ou aumente --espera-min.")
                if com_execucoes:
                    _execucoes_sem_trava()
                return NAO_EXECUTADA
    except _ErroNaAuditoria as erro:
        print(f"AUDITORIA FALHOU durante a leitura (trava liberada): {erro}")
        return ERRO
    except OSError as erro:
        print(f"AUDITORIA NÃO EXECUTADA: não consegui usar a trava dos jobs ({bloqueio.CAMINHO_LOCK}): {erro}. "
              "Sem sincronização garantida, a comparação não foi feita.")
        if com_execucoes:
            _execucoes_sem_trava()
        return NAO_EXECUTADA
    if problemas:
        print(f"DIVERGÊNCIA CONFIRMADA: {problemas} problema(s) com CSV e página lidos sob a trava dos jobs "
              "(não é efeito de busca em andamento).")
        return DIVERGENCIA
    print("CONSISTÊNCIA CONFIRMADA: CSV e página lidos sob a trava dos jobs (estado estável).")
    return OK


def _args_consistencia(args: list[str]) -> tuple[float, bool] | None:
    """(espera em segundos, bloqueante) ou None se os argumentos forem inválidos."""
    bloqueante = "--sem-esperar" not in args
    espera_min = os.environ.get("AUDITAR_ESPERA_MIN") or ESPERA_PADRAO_MIN
    if "--espera-min" in args:
        i = args.index("--espera-min")
        espera_min = args[i + 1] if i + 1 < len(args) else ""
    try:
        espera_min = float(espera_min)
    except ValueError:
        return None
    if espera_min < 0:
        return None
    return espera_min * 60, bloqueante


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(__doc__)
    elif args[0] == "anuncio" and len(args) > 1:
        cmd_anuncio(args[1])
    elif args[0] == "regiao" and len(args) > 1:
        cmd_regiao(" ".join(args[1:]))
    elif args[0] == "execucoes":
        cmd_execucoes(args[1] if len(args) > 1 else None)
    elif args[0] == "consistencia":
        opcoes = _args_consistencia(args[1:])
        if opcoes is None:
            print("uso: python -m procurador.qualidade.auditar consistencia [--espera-min N] [--sem-esperar]  (N = minutos, >= 0)")
            sys.exit(NAO_EXECUTADA)
        sys.exit(consistencia_sincronizada(*opcoes))
    elif args[0] == "tudo":
        opcoes = _args_consistencia(args[1:])
        if opcoes is None:
            print("uso: python -m procurador.qualidade.auditar tudo [--espera-min N] [--sem-esperar]  (N = minutos, >= 0)")
            sys.exit(NAO_EXECUTADA)
        sys.exit(consistencia_sincronizada(*opcoes, com_execucoes=True))
    else:
        print(__doc__)

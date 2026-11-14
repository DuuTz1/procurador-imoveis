"""Aviso no Telegram quando entra anúncio novo dentro dos critérios (aluguel).

Configuração em notificacoes.json (fora do controle de versão, só leitura do dono):
    {"telegram_token": "<token do @BotFather>", "telegram_chat_id": "<preenchido sozinho>"}
O chat_id é descoberto pela primeira mensagem que você mandar pro bot
(./.venv/bin/python -m procurador.jobs.notificar --configurar).

O que é avisado: anúncio ATIVO que ainda não foi avisado. Pra não avisar de casa que
depois some por "não aceita animais" / "divide o lote", espera a descrição ser lida; se
o portal não deixar ler (OLX, DF Imóveis bloqueados), avisa depois de ESPERA_DESCRICAO_H
com a ressalva. O mesmo imóvel em outro portal não gera segundo aviso.
Falha de rede ou de configuração nunca derruba a busca: só imprime e segue.
"""
import csv
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from procurador.nucleo import caminhos

DIR = caminhos.pasta_dados()
CAMINHO_CONFIG = os.path.join(DIR, "notificacoes.json")
CAMINHO_ENVIADOS = os.path.join(DIR, "notificacoes_enviadas.json")
ESPERA_DESCRICAO_H = 3
MAX_POR_RODADA = 8  # acima disso vai um resumo só, pra não virar enxurrada


def _config() -> dict:
    try:
        with open(CAMINHO_CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _api(token: str, metodo: str, **params) -> dict:
    dados = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{metodo}", data=dados, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:  # o Telegram explica o erro no corpo
        try:
            return json.load(e)
        except Exception:
            return {"ok": False, "description": f"HTTP {e.code}"}


def configurar() -> str:
    """Descobre o chat_id pela última mensagem recebida pelo bot e grava no arquivo."""
    cfg = _config()
    token = (cfg.get("telegram_token") or "").strip()
    if not token:
        return "Falta o telegram_token em notificacoes.json."
    eu = _api(token, "getMe")
    if not eu.get("ok"):
        return f"O Telegram recusou o token: {eu.get('description')}"
    nome = eu["result"].get("username", "")
    if not cfg.get("telegram_chat_id"):
        conversas = [u["message"]["chat"] for u in _api(token, "getUpdates").get("result", [])
                     if u.get("message", {}).get("chat", {}).get("type") == "private"]
        if not conversas:
            return f"Token certo (bot @{nome}), mas ele ainda não recebeu mensagem. Abra a conversa com @{nome}, mande um 'oi' e rode de novo."
        cfg["telegram_chat_id"] = str(conversas[-1]["id"])
        with open(CAMINHO_CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.chmod(CAMINHO_CONFIG, 0o600)
    r = enviar("✅ Procurador de Imóveis conectado. Os anúncios novos de aluguel vão chegar por aqui.")
    return f"Bot @{nome} configurado e mensagem de teste enviada." if r else f"Bot @{nome}: não consegui enviar a mensagem de teste."


def enviar(texto: str) -> bool:
    cfg = _config()
    token, chat = (cfg.get("telegram_token") or "").strip(), str(cfg.get("telegram_chat_id") or "").strip()
    if not token or not chat:
        return False
    try:
        r = _api(token, "sendMessage", chat_id=chat, text=texto[:4000])
    except Exception as e:  # noqa: BLE001 — rede fora do ar não pode derrubar a busca
        print(f"[aviso] não consegui falar com o Telegram: {type(e).__name__}")
        return False
    if not r.get("ok"):
        print(f"[aviso] o Telegram recusou a mensagem: {r.get('description')}")
    return bool(r.get("ok"))


def _chave_imovel(r: dict):
    """Mesmo imóvel em outro portal (cidade + preço + quartos + área) — None se não dá pra comparar."""
    if not r.get("area_m2") or not r.get("cidade"):
        return None
    return "|".join((r["cidade"], r.get("preco_num", ""), r.get("quartos", ""), r["area_m2"]))


def _texto(r: dict) -> str:
    ressalva = "" if r.get("detalhe_ok") == "1" else "\n⚠ descrição ainda não lida (pet / lote não conferidos)"
    return (f"🏠 {r['preco']} · {r.get('cidade') or '?'} · {r.get('quartos') or '?'} qts · {r.get('area_m2') or '?'} m² · {r['site']}\n"
            f"{r['titulo'][:120]}{ressalva}\n{r['link']}")


def pendentes(linhas: list[dict], enviados: dict, agora: datetime) -> list[dict]:
    """Anúncios a avisar agora (função pura, pra testar sem rede)."""
    ja, imoveis = set(enviados.get("ids", [])), set(enviados.get("imoveis", []))
    limite = (agora - timedelta(hours=ESPERA_DESCRICAO_H)).strftime("%Y-%m-%d %H:%M")
    saida = []
    for r in sorted(linhas, key=lambda r: r.get("encontrado_em", "")):
        chave = f"{r['site']}:{r['id']}"
        if r.get("excluido") or chave in ja:
            continue
        if r.get("detalhe_ok") != "1" and (r.get("encontrado_em") or "") > limite:
            continue  # espera a descrição (os filtros de pet/lote ainda podem tirar o anúncio)
        imovel = _chave_imovel(r)
        if imovel and imovel in imoveis:
            ja.add(chave)  # mesmo imóvel já avisado por outro portal
            continue
        if imovel:
            imoveis.add(imovel)
        ja.add(chave)
        saida.append(r)
    enviados["ids"], enviados["imoveis"] = sorted(ja), sorted(imoveis)
    return saida


def avisar_novos(caminho_csv: str, agora: datetime | None = None, enviar_fn=None) -> int:
    """Chamado no fim de cada busca de aluguel. Devolve quantos avisos mandou."""
    enviar_fn = enviar_fn or enviar
    cfg = _config()
    if enviar_fn is enviar and not (cfg.get("telegram_token") and cfg.get("telegram_chat_id")):
        return 0
    with open(caminho_csv, newline="", encoding="utf-8") as f:
        linhas = list(csv.DictReader(f))
    primeira_vez = not os.path.exists(CAMINHO_ENVIADOS)
    try:
        with open(CAMINHO_ENVIADOS, encoding="utf-8") as f:
            enviados = json.load(f)
    except (OSError, json.JSONDecodeError):
        enviados = {}
    if primeira_vez:
        # não despeja a base inteira no celular: o que já está na página conta como avisado
        ativos = [r for r in linhas if not r.get("excluido")]
        enviados = {"ids": sorted(f"{r['site']}:{r['id']}" for r in ativos),
                    "imoveis": sorted({c for c in map(_chave_imovel, ativos) if c})}
        novos = []
    else:
        novos = pendentes(linhas, enviados, agora or datetime.now())
    mandados = 0
    if len(novos) > MAX_POR_RODADA:
        resumo = "\n".join(f"• {r['preco']} · {r.get('cidade') or '?'} · {r.get('quartos') or '?'} qts — {r['link']}" for r in novos[:25])
        mandados = len(novos) if enviar_fn(f"🏠 {len(novos)} anúncios novos de aluguel:\n{resumo}") else 0
    else:
        for r in novos:
            if enviar_fn(_texto(r)):
                mandados += 1
            else:  # não marca como avisado o que não saiu: tenta de novo na próxima busca
                enviados["ids"] = [i for i in enviados["ids"] if i != f"{r['site']}:{r['id']}"]
                enviados["imoveis"] = [i for i in enviados["imoveis"] if i != _chave_imovel(r)]
    if novos and not mandados and len(novos) > MAX_POR_RODADA:
        return 0  # resumo não saiu: não grava, tenta de novo na próxima
    with open(CAMINHO_ENVIADOS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(enviados, f, ensure_ascii=False)
    os.replace(CAMINHO_ENVIADOS + ".tmp", CAMINHO_ENVIADOS)
    if mandados:
        print(f"[aviso] {mandados} anúncio(s) novo(s) avisado(s) no Telegram.")
    return mandados


if __name__ == "__main__":
    if "--configurar" in sys.argv:
        print(configurar())
    else:
        print(avisar_novos(os.path.join(DIR, "anuncios.csv")), "aviso(s) enviado(s).")

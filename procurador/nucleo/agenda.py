"""De quanto em quanto tempo as buscas automáticas rodam (escolhido na página de configuração).

Os timers do systemd continuam sendo quem dispara; aqui só se grava um "drop-in"
(<timer>.d/intervalo.conf) com o horário escolhido e se recarrega o timer. Fora do Linux
com systemd (ver procurador/instalacao.py) nada é alterado e `aplicar` devolve um aviso.
A janela continua sendo das 5h às 23h — de madrugada não busca.
"""
import os
import shutil
import subprocess

TIMERS = {"aluguel": "procurador-imoveis-scan.timer", "venda": "procurador-imoveis-venda-scan.timer"}
MINUTO = {"aluguel": "00", "venda": "05"}  # a venda começa 5 min depois, como sempre foi
# minutos -> horas do dia (expressão do OnCalendar). 0 = busca automática pausada.
# Não há opção abaixo de 1 hora: OLX e DF Imóveis já bloqueiam no ritmo de hora em hora.
HORAS = {
    60: "05..23",
    120: "05..23/2",
    180: "05..23/3",
    360: "05..23/6",
    720: "05,17",
    1440: "06",
}
OPCOES = [0] + sorted(HORAS)
PADRAO = {"aluguel": 60, "venda": 180}


def validar(modo: str, minutos) -> int:
    try:
        minutos = int(minutos)
    except (TypeError, ValueError):
        return PADRAO[modo]
    return minutos if minutos in OPCOES else PADRAO[modo]


def _systemctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=20)


def disponivel() -> bool:
    return bool(shutil.which("systemctl")) and _systemctl("cat", TIMERS["aluguel"]).returncode == 0


def aplicar(modo: str, minutos: int) -> dict:
    """Põe o timer no intervalo escolhido (ou pausa, com 0)."""
    minutos = validar(modo, minutos)
    if not disponivel():
        return {"ok": False, "mensagem": "Intervalo salvo, mas este computador não usa os timers do systemd — "
                                         "o agendamento não foi alterado."}
    timer = TIMERS[modo]
    if minutos == 0:
        r = _systemctl("disable", "--now", timer)
        return {"ok": r.returncode == 0, "mensagem": "Busca automática pausada." if r.returncode == 0 else r.stderr.strip()}
    pasta = os.path.expanduser(f"~/.config/systemd/user/{timer}.d")
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, "intervalo.conf"), "w", encoding="utf-8") as f:
        # a 1ª linha vazia apaga o horário original do timer; a 2ª põe o escolhido
        f.write(f"# gerado pela página de configuração (procurador/nucleo/agenda.py)\n[Timer]\nOnCalendar=\n"
                f"OnCalendar=*-*-* {HORAS[minutos]}:{MINUTO[modo]}:00\n")
    for passo in (("daemon-reload",), ("enable", timer), ("restart", timer)):
        r = _systemctl(*passo)
        if r.returncode != 0:
            return {"ok": False, "mensagem": f"Não consegui aplicar o intervalo: {r.stderr.strip()}"}
    return {"ok": True, "mensagem": "Intervalo aplicado."}


def proxima(modo: str) -> str:
    """Quando é a próxima busca automática ("" se não der pra saber, "pausada" se desligada)."""
    if not shutil.which("systemctl"):
        return ""
    timer = TIMERS[modo]
    if _systemctl("is-active", timer).stdout.strip() != "active":
        return "pausada"
    saida = _systemctl("show", timer, "-p", "NextElapseUSecRealtime", "--value").stdout.strip()
    # "Fri 2026-11-13 13:00:00 -03" -> "13/11 13:00"
    partes = saida.split()
    if len(partes) >= 3 and partes[1].count("-") == 2:
        _, mes, dia = partes[1].split("-")
        return f"{dia}/{mes} {partes[2][:5]}"
    return ""

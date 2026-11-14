"""Extrai o valor do condomínio do texto de uma página de anúncio de aluguel.

O preço que o app mostra e filtra é aluguel + condomínio (o que realmente se paga
por mês); IPTU fica de fora porque muitos anúncios nem informam. Os sites mostram
isso de jeitos parecidos ("Condomínio R$ 600", "Condomínio: R$ 0", "Condomínio
Não informado") ou só escrevem na descrição ("Valor do condomínio: R$ 250,00")."""
import re
from datetime import datetime, timedelta

# só aceita o valor logo depois do rótulo (com ":" "-" "de" etc. no meio) — "condomínio
# fechado R$ 3.500 de aluguel" não pode virar condomínio de 3.500.
_PADRAO = re.compile(
    r"condom[ií]nio\s*(?:[:=\-–]|de|do\s+valor\s+de|no\s+valor\s+de|valor(?:\s+de)?)?\s*R\$\s*([\d.]+)(?:,(\d{1,2}))?",
    re.IGNORECASE,
)
# acima disso é quase certo erro de leitura (um condomínio de casa não custa isso)
LIMITE_PLAUSIVEL = 5000


def extrair_condominio(texto: str) -> int | None:
    """Valor em reais, 0 se o anúncio diz R$ 0, None se não achou nada confiável."""
    if not texto:
        return None
    for m in _PADRAO.finditer(texto):
        valor = int(m.group(1).replace(".", "") or 0)
        if 0 <= valor <= LIMITE_PLAUSIVEL:
            return valor
    return None


def aplicar_total(registro: dict, condominio: int | None) -> None:
    """Grava condomínio e reescreve preco/preco_num como aluguel + condomínio.

    Guarda o aluguel original em preco_aluguel, então reprocessar o mesmo anúncio
    nunca soma o condomínio duas vezes."""
    if condominio is None:
        return
    try:
        aluguel = int(float(registro.get("preco_aluguel") or registro.get("preco_num") or 0))
    except ValueError:
        return
    if not aluguel:
        return
    registro["preco_aluguel"] = str(aluguel)
    registro["condominio"] = str(condominio)
    total = aluguel + condominio
    registro["preco_num"] = str(total)
    registro["preco"] = f"R$ {total:,}".replace(",", ".")


# --- Estado da confirmação do condomínio (aluguel) -------------------------------
# Guardado em `condominio_status`; CSVs antigos não têm a coluna: aí vale o valor de
# `condominio` (preenchido = CONFIRMADO, vazio = PENDENTE). O valor de `condominio` é
# sempre a palavra final: só é preenchido com condomínio lido de verdade (R$ 0 incluído
# quando a página diz R$ 0) — nenhum outro estado grava número.
CONFIRMADO = "CONFIRMADO"          # condomínio extraído (inclusive R$ 0 explícito)
NAO_INFORMADO = "NAO_INFORMADO"    # página carregou direito, a fonte não informa o valor
FALHA_EXTRACAO = "FALHA_EXTRACAO"  # erro técnico, timeout, página vazia/estrutura inesperada
BLOQUEADO = "BLOQUEADO"            # a fonte impediu o acesso
PENDENTE = "PENDENTE"              # ainda não tentado / indeterminado
ESTADOS = (CONFIRMADO, NAO_INFORMADO, FALHA_EXTRACAO, BLOQUEADO, PENDENTE)
ROTULO_ESTADO = {CONFIRMADO: "confirmado", NAO_INFORMADO: "o anúncio não informa o valor",
                 FALHA_EXTRACAO: "falha ao ler a página", BLOQUEADO: "fonte bloqueou o acesso",
                 PENDENTE: "ainda não verificado"}

# Política de rechecagem (documentada no README):
RECHECAGEM_NAO_INFORMADO = timedelta(days=14)   # fonte não informa: só revisita a cada 14 dias
ESPERA_BLOQUEIO = timedelta(hours=6)            # fonte bloqueou: nenhuma visita a ela por 6 h
BACKOFF_FALHA = (timedelta(hours=1), timedelta(hours=4), timedelta(hours=12), timedelta(hours=24))
MAX_TENTATIVAS_FALHA = 5                        # depois disso, só 1 nova tentativa por semana
ESPERA_FALHA_ESGOTADA = timedelta(days=7)
_FORMATO = "%Y-%m-%d %H:%M"


def status_condominio(registro: dict) -> str:
    if str(registro.get("condominio") or "").strip() != "":
        return CONFIRMADO
    gravado = registro.get("condominio_status")
    if gravado in ESTADOS and gravado != CONFIRMADO:
        return gravado
    return PENDENTE


def custo_total_confirmado(registro: dict) -> bool:
    """True quando o preço guardado é o custo mensal total (QuintoAndar já traz o total)."""
    return registro.get("site") == "QuintoAndar" or status_condominio(registro) == CONFIRMADO


def deve_tentar(registro: dict, agora: datetime | None = None) -> bool:
    if status_condominio(registro) == CONFIRMADO:
        return False
    proxima = registro.get("condominio_proxima") or ""
    if not proxima:
        return True
    try:
        return (agora or datetime.now()) >= datetime.strptime(proxima, _FORMATO)
    except ValueError:
        return True


def site_em_espera(registros: list[dict], site: str, agora: datetime | None = None) -> bool:
    """True se a fonte bloqueou há menos de ESPERA_BLOQUEIO (algum registro BLOQUEADO com
    espera ainda em vigor)."""
    agora = agora or datetime.now()
    return any(r.get("site") == site and status_condominio(r) == BLOQUEADO
               and not deve_tentar(r, agora) for r in registros)


def _agendar(registro: dict, quando: datetime, espera: timedelta) -> None:
    registro["condominio_proxima"] = (quando + espera).strftime(_FORMATO)


def registrar_tentativa(registro: dict, detalhe: dict | None = None, erro: bool = False,
                        agora: datetime | None = None) -> str:
    """Aplica o resultado de uma visita à página do anúncio e devolve o novo estado.

    Só um condomínio realmente lido muda `condominio`/`preco_num`; erro, bloqueio, página
    vazia ou ausência do valor nunca viram R$ 0 e não tocam num valor já confirmado."""
    agora = agora or datetime.now()
    if status_condominio(registro) == CONFIRMADO and not (detalhe and detalhe.get("condominio") is not None):
        return CONFIRMADO
    try:
        tentativas = int(registro.get("condominio_tentativas") or 0)
    except ValueError:
        tentativas = 0
    detalhe = detalhe or {}

    if not erro and detalhe.get("bloqueado"):
        registro["condominio_status"] = BLOQUEADO
        _agendar(registro, agora, ESPERA_BLOQUEIO)
        return BLOQUEADO

    pagina_vazia = not detalhe.get("fotos") and not detalhe.get("descricao")
    if erro or pagina_vazia:
        tentativas += 1
        registro["condominio_status"] = FALHA_EXTRACAO
        registro["condominio_tentativas"] = str(tentativas)
        espera = (ESPERA_FALHA_ESGOTADA if tentativas >= MAX_TENTATIVAS_FALHA
                  else BACKOFF_FALHA[min(tentativas - 1, len(BACKOFF_FALHA) - 1)])
        _agendar(registro, agora, espera)
        return FALHA_EXTRACAO

    valor = detalhe.get("condominio")
    # Condomínio IGUAL ao aluguel é erro de preenchimento do anunciante (digitou o aluguel no
    # campo do condomínio — OLX 1550334062: "Aluguel R$ 4.000 / Condomínio R$ 4.000"). Somar
    # dobrava o preço e escondia o anúncio; fica como não informado (custo total pendente).
    try:
        aluguel = int(float(registro.get("preco_aluguel") or registro.get("preco_num") or 0))
    except ValueError:
        aluguel = 0
    if valor is not None and valor > 0 and valor == aluguel:
        valor = None
    if valor is None:
        registro["condominio_status"] = NAO_INFORMADO
        registro["condominio_tentativas"] = "0"
        _agendar(registro, agora, RECHECAGEM_NAO_INFORMADO)
        return NAO_INFORMADO

    aplicar_total(registro, valor)
    if str(registro.get("condominio") or "") == "":  # aluguel ilegível: aplicar_total recusou
        registro["condominio_status"] = FALHA_EXTRACAO
        registro["condominio_tentativas"] = str(tentativas + 1)
        _agendar(registro, agora, BACKOFF_FALHA[0])
        return FALHA_EXTRACAO
    registro["condominio_status"] = CONFIRMADO
    registro["condominio_tentativas"] = "0"
    registro["condominio_proxima"] = ""
    return CONFIRMADO

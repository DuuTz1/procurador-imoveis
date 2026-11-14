"""Registro estruturado das execuções: uma linha JSON por portal em cada busca,
em execucoes.jsonl. Substitui a leitura de texto livre do journal pra responder
"o que aconteceu com o site X na execução Y": quantos anúncios vieram, se a
busca foi completa, quantos eram novos, quantos foram dados como removidos etc.

Estados (`estado`):
  concluida   a busca percorreu a lista até o fim (ou bateu com o total do site)
  incompleta  a busca parou antes do fim (limite de páginas, erro, bloqueio) —
              nada é marcado como removido por causa dela
  suspeita    a busca terminou, mas trouxe bem menos que o esperado (vazia ou
              < metade dos ativos conhecidos) — também não conta ausência
  falha       exceção durante a busca
"""
import json
import os
import time
import uuid
from datetime import datetime
from procurador.nucleo import caminhos

CAMINHO = caminhos.arquivo("execucoes.jsonl")
# a busca manual recebe o id do servidor (PROCURADOR_RUN_ID) pra página de configuração
# mostrar só o resultado dela, sem misturar com a busca agendada que rodar em seguida
RUN_ID = os.environ.get("PROCURADOR_RUN_ID") or datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def registrar(modo: str, site: str, **campos) -> None:
    linha = {"run_id": RUN_ID, "quando": datetime.now().isoformat(timespec="seconds"),
             "modo": modo, "site": site, **campos}
    try:
        with open(CAMINHO, "a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    except OSError:
        pass  # log nunca pode derrubar a busca


def carregar(caminho: str = CAMINHO) -> list[dict]:
    if not os.path.exists(caminho):
        return []
    saida = []
    with open(caminho, encoding="utf-8") as f:
        for linha in f:
            try:
                saida.append(json.loads(linha))
            except json.JSONDecodeError:
                continue
    return saida


class Cronometro:
    def __init__(self):
        self.inicio = time.time()

    def segundos(self) -> float:
        return round(time.time() - self.inicio, 1)

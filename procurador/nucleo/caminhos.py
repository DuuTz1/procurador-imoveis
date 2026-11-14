"""Onde ficam o código e, separado, os dados de execução.

RAIZ    a pasta do repositório (onde estão README.md e requirements.txt).
dados/  tudo o que o sistema gera ou guarda ao rodar: CSVs, páginas geradas, histórico,
        estado, logs, travas, configuração pessoal e o token de aviso. Fica fora do git.
        Para guardar em outro lugar, defina a variável de ambiente PROCURADOR_DADOS
        (antes de iniciar o programa: os caminhos são lidos na importação dos módulos).

Nenhum outro módulo deve montar caminho de dado a partir de __file__.
"""
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ESTATICOS = RAIZ / "procurador" / "web" / "estaticos"  # páginas fixas: configuração, importação do DF Imóveis


def pasta_dados() -> str:
    pasta = os.environ.get("PROCURADOR_DADOS") or str(RAIZ / "dados")
    os.makedirs(pasta, exist_ok=True)
    return pasta


def arquivo(nome: str) -> str:
    """Caminho de um arquivo dentro da pasta de dados."""
    return os.path.join(pasta_dados(), nome)


def pasta(nome: str) -> str:
    """Subpasta da pasta de dados (criada se não existir)."""
    caminho = os.path.join(pasta_dados(), nome)
    os.makedirs(caminho, exist_ok=True)
    return caminho

"""Guarda os anúncios encontrados num CSV local e detecta o que é novo."""
import csv
import os
from datetime import datetime

CAMPOS = [
    "id", "site", "titulo", "preco", "preco_num", "localizacao", "cidade",
    "area_m2", "quartos", "banheiros", "link", "imagens", "excluido",
    "detalhe_ok", "vezes_ausente", "encontrado_em", "tipo_imovel", "area_terreno_m2",
    "aceita_financiamento", "condominio", "preco_aluguel",
    "condominio_status", "condominio_tentativas", "condominio_proxima",
    "pagina_status", "pagina_verificada_em",
    "preco_anterior", "preco_mudou_em",  # último preço total antes da mudança mais recente
]


def carregar_ids_existentes(caminho_csv: str) -> set[tuple[str, str]]:
    """Retorna pares (site, id) já salvos — o id sozinho não é único entre sites."""
    if not os.path.exists(caminho_csv):
        return set()
    with open(caminho_csv, newline="", encoding="utf-8") as f:
        return {(linha["site"], linha["id"]) for linha in csv.DictReader(f)}


def carregar_todos(caminho_csv: str) -> list[dict]:
    if not os.path.exists(caminho_csv):
        return []
    with open(caminho_csv, newline="", encoding="utf-8") as f:
        linhas = list(csv.DictReader(f))
    for linha in linhas:  # CSV antigo (sem colunas novas) continua legível
        for campo in CAMPOS:
            if linha.get(campo) is None:
                linha[campo] = ""
    return linhas


def salvar_todos(caminho_csv: str, linhas: list[dict]) -> None:
    """Grava num arquivo temporário e troca no final (os.replace é atômico): se o
    processo morrer no meio da escrita, o CSV anterior continua intacto em vez de
    ficar truncado."""
    temporario = caminho_csv + ".tmp"
    try:
        with open(temporario, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore", restval="")
            writer.writeheader()
            for linha in linhas:
                writer.writerow(linha)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporario, caminho_csv)
    except BaseException:
        if os.path.exists(temporario):
            os.remove(temporario)
        raise


def _migrar_cabecalho(caminho_csv: str) -> None:
    """Se o CSV foi gravado com menos colunas, reescreve com CAMPOS antes de anexar
    (anexar com cabeçalho antigo desalinharia as colunas novas)."""
    with open(caminho_csv, newline="", encoding="utf-8") as f:
        cabecalho = next(csv.reader(f), [])
    if cabecalho != CAMPOS:
        salvar_todos(caminho_csv, carregar_todos(caminho_csv))


def salvar_um(caminho_csv: str, anuncio: dict) -> None:
    arquivo_existe = os.path.exists(caminho_csv)
    if arquivo_existe:
        _migrar_cabecalho(caminho_csv)
    with open(caminho_csv, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="ignore", restval="")
        if not arquivo_existe:
            writer.writeheader()
        linha = {**anuncio, "encontrado_em": datetime.now().strftime("%Y-%m-%d %H:%M")}
        linha["imagens"] = "|".join(anuncio.get("imagens") or [])
        writer.writerow(linha)

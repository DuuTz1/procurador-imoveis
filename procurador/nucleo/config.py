"""Parâmetros de busca ajustáveis pela página /configuracao.html — lidos
por procurador/jobs/aluguel.py (o que buscar) e procurador/nucleo/filtros.py (o que descartar)."""
import json
import os

from procurador.nucleo import agenda
from procurador.nucleo import caminhos

CAMINHO_CONFIG = caminhos.arquivo("config.json")
CAMINHO_CONFIG_VENDA = caminhos.arquivo("config_venda.json")

PADRAO = {
    "preco_max": 3800,
    "quartos_min": 3,
    "exigir_aceita_pet": True,
    "exigir_imovel_inteiro": True,
    "intervalo_min": agenda.PADRAO["aluguel"],  # de quanto em quanto tempo a busca automática roda (0 = pausada)
}

# Sem exigir_aceita_pet/exigir_imovel_inteiro: são conceitos de aluguel, não
# fazem sentido pra um anúncio de venda. quartos_min só vale pra casas — lote
# não tem quarto, então a busca de lote ignora esse parâmetro (ver procurador/jobs/venda.py).
# area_lote_min/area_lote_max (m²) são o oposto: só valem pra lote/terreno,
# a busca de casa ignora os dois. 0 em qualquer um dos dois = sem limite
# naquele lado (min 0 = sem piso, max 0 = sem teto).
# preco_min_lote existe porque vários sites (visto bastante no ZAP) têm anúncio
# de lote parcelado onde o preço mostrado na busca é só a parcela mensal (ex:
# R$ 1.599), não o valor total do terreno (que gira na casa dos R$ 300 mil) —
# nenhum terreno de verdade no DF custa poucos milhares, então um preço mínimo
# plausível filtra isso na hora, sem depender de abrir o anúncio pra descobrir
# pela descrição (mais lento, e às vezes nem clarifica).
PADRAO_VENDA = {
    "preco_max": 900000,
    "quartos_min": 3,
    "area_lote_min": 0,
    "area_lote_max": 0,
    "preco_min_lote": 50000,
    "intervalo_min": agenda.PADRAO["venda"],
}


def carregar() -> dict:
    if not os.path.exists(CAMINHO_CONFIG):
        return dict(PADRAO)
    with open(CAMINHO_CONFIG, encoding="utf-8") as f:
        salvo = json.load(f)
    return {**PADRAO, **salvo}


def salvar(config: dict) -> dict:
    """Só aceita as chaves conhecidas, com validação básica de tipo/faixa —
    o resto do config atual é preservado."""
    atual = carregar()

    if "preco_max" in config:
        atual["preco_max"] = max(0, int(config["preco_max"]))
    if "quartos_min" in config:
        atual["quartos_min"] = max(0, int(config["quartos_min"]))
    if "exigir_aceita_pet" in config:
        atual["exigir_aceita_pet"] = bool(config["exigir_aceita_pet"])
    if "exigir_imovel_inteiro" in config:
        atual["exigir_imovel_inteiro"] = bool(config["exigir_imovel_inteiro"])
    if "intervalo_min" in config:
        atual["intervalo_min"] = agenda.validar("aluguel", config["intervalo_min"])

    with open(CAMINHO_CONFIG, "w", encoding="utf-8") as f:
        json.dump(atual, f, ensure_ascii=False, indent=2)
    return atual


def carregar_venda() -> dict:
    if not os.path.exists(CAMINHO_CONFIG_VENDA):
        return dict(PADRAO_VENDA)
    with open(CAMINHO_CONFIG_VENDA, encoding="utf-8") as f:
        salvo = json.load(f)
    return {**PADRAO_VENDA, **salvo}


def salvar_venda(config: dict) -> dict:
    atual = carregar_venda()

    if "preco_max" in config:
        atual["preco_max"] = max(0, int(config["preco_max"]))
    if "quartos_min" in config:
        atual["quartos_min"] = max(0, int(config["quartos_min"]))
    if "area_lote_min" in config:
        atual["area_lote_min"] = max(0, int(config["area_lote_min"]))
    if "area_lote_max" in config:
        atual["area_lote_max"] = max(0, int(config["area_lote_max"]))
    if "preco_min_lote" in config:
        atual["preco_min_lote"] = max(0, int(config["preco_min_lote"]))
    if "intervalo_min" in config:
        atual["intervalo_min"] = agenda.validar("venda", config["intervalo_min"])

    with open(CAMINHO_CONFIG_VENDA, "w", encoding="utf-8") as f:
        json.dump(atual, f, ensure_ascii=False, indent=2)
    return atual

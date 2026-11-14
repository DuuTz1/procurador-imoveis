"""Move os dados do layout antigo (arquivos soltos na raiz do projeto) para dados/.

Uso (com os timers parados e nenhuma busca rodando):
    python -m procurador.manutencao.migrar_layout --simular   # só mostra o que faria
    python -m procurador.manutencao.migrar_layout             # move de verdade

Idempotente: o que já está em dados/ não é tocado; se o mesmo nome existe nos dois lugares,
nada é sobrescrito (vira aviso e o script sai com código 2). Move com rename no mesmo disco
(instantâneo, sem copiar nem apagar nada). Se alguma trava de busca estiver ocupada, aborta.
"""
import argparse
import glob
import os
import shutil
import sys

from procurador.nucleo import bloqueio, caminhos

ARQUIVOS = [
    "anuncios.csv", "anuncios_venda.csv", "anuncios.html", "anuncios_venda.html", "execucoes.jsonl",
    "config.json", "config_venda.json", "notificacoes.json", "notificacoes_enviadas.json",
    "dfimoveis_bloqueio.json", "quintoandar_ids_vistos.txt", "quintoandar_ids_vistos_venda.txt",
    "olx_cidade_revisada.txt", "rechecagem_descricoes.json", "relatorio_harness.md", "relatorio_harness.json",
    "busca_manual_aluguel.log", "busca_manual_venda.log",
]
GLOBS = ["run*.log"]
PASTAS = ["importar_dfimoveis", "backups", "harness_cache"]
TRAVAS = [".scan.lock", ".scan.lock.venda", ".portal_olx.lock", ".portal_dfimoveis.lock"]  # sempre recriadas em dados/


def planejar(raiz: str, dados: str):
    mover, conflitos = [], []
    nomes = list(ARQUIVOS) + PASTAS
    for g in GLOBS:
        nomes += [os.path.basename(p) for p in sorted(glob.glob(os.path.join(raiz, g)))]
    for nome in nomes:
        origem, destino = os.path.join(raiz, nome), os.path.join(dados, nome)
        if not os.path.lexists(origem):
            continue
        (conflitos if os.path.lexists(destino) else mover).append((origem, destino))
    return mover, conflitos


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--simular", action="store_true", help="mostra o que faria, sem mover nada")
    a = ap.parse_args(argv)
    raiz, dados = str(caminhos.RAIZ), caminhos.pasta_dados()
    if os.path.realpath(raiz) == os.path.realpath(dados):
        print("A pasta de dados é a própria raiz do projeto: nada a migrar.")
        return 0
    mover, conflitos = planejar(raiz, dados)

    if not a.simular:
        # as travas antigas (na raiz) não podem estar seguradas: se estiverem, há busca rodando
        for nome in TRAVAS:
            antiga = os.path.join(raiz, nome)
            if os.path.exists(antiga):
                with bloqueio._trava(antiga, 0, 1) as livre:
                    if not livre:
                        print(f"Há uma busca em andamento (trava {nome} ocupada). Pare os timers, espere terminar e rode de novo.")
                        return 3
    for origem, destino in mover:
        print(f"{'[simulação] ' if a.simular else ''}mover {os.path.relpath(origem, raiz)}  ->  dados/{os.path.basename(destino)}")
        if not a.simular:
            shutil.move(origem, destino)
    if not a.simular:
        for nome in TRAVAS:  # travas são só arquivos de trava: as antigas ficam sem uso e podem sair
            antiga = os.path.join(raiz, nome)
            if os.path.exists(antiga):
                os.remove(antiga)
    for origem, destino in conflitos:
        print(f"AVISO: {os.path.relpath(origem, raiz)} e dados/{os.path.basename(destino)} existem nos dois lugares; não mexi em nenhum.")
    if not mover and not conflitos:
        print("Nada a migrar (já está tudo em dados/ ou não há dados antigos na raiz).")
    else:
        print(f"{'Simulado' if a.simular else 'Migrado'}: {len(mover)} item(ns); {len(conflitos)} conflito(s).")
    return 2 if conflitos else 0


if __name__ == "__main__":
    sys.exit(main())

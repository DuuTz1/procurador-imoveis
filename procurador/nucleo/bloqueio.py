"""Travas de arquivo entre os processos do sistema.

trava_scan(base=...)  uma por base de dados: "aluguel" (anuncios.csv) e "venda"
    (anuncios_venda.csv). Impede que dois processos gravem o MESMO CSV ao mesmo tempo.
    Aluguel e venda gravam arquivos diferentes, então rodam em paralelo (desde 13/11/2026;
    antes era uma trava só e o aluguel esperava a venda inteira, 26-108 min).

trava_portal(site)  uma por portal que bloqueia robô (OLX, DF Imóveis). Com aluguel e
    venda em paralelo, sem ela os dois visitariam o mesmo portal no mesmo minuto e o
    ritmo de visitas dobraria. Os outros portais não têm trava: correm juntos."""
import os
from contextlib import contextmanager
from procurador.nucleo import caminhos

CAMINHO_LOCK = caminhos.arquivo(".scan.lock")

# fcntl só existe em Linux/Mac — no Windows a mesma trava é feita com msvcrt
# (trava o 1º byte do arquivo; some sozinha se o processo morrer, igual flock).
if os.name == "nt":
    import msvcrt

    def _travar(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _destravar(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _travar(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _destravar(f):
        fcntl.flock(f, fcntl.LOCK_UN)


@contextmanager
def trava_scan(esperar_seg: float = 0, intervalo_seg: float = 10, base: str = "aluguel"):
    """Dá `True` se conseguiu a trava (ninguém mais mexendo no CSV agora) ou
    `False` se já tem outro processo rodando — quem chamar deve simplesmente
    desistir dessa vez. Com esperar_seg, tenta de novo até esse prazo antes de
    desistir: os scans usam isso pra não pular a execução inteira só porque um
    job curto de completar (no máx. ~12 min) estava rodando naquele minuto.
    intervalo_seg é de quanto em quanto tempo tenta de novo (os jobs usam o padrão)."""
    # CAMINHO_LOCK é lido na hora (os testes apontam ele pra um arquivo temporário)
    if base == "todas":
        # a auditoria compara as duas bases: segura as duas travas (sempre nessa ordem;
        # só ela pega mais de uma, então não há como dois processos se esperarem em círculo)
        import time
        fim = time.time() + esperar_seg
        with _trava(CAMINHO_LOCK, esperar_seg, intervalo_seg) as a:
            if not a:
                yield False
                return
            with _trava(f"{CAMINHO_LOCK}.venda", max(0, fim - time.time()), intervalo_seg) as b:
                yield b
        return
    with _trava(CAMINHO_LOCK if base == "aluguel" else f"{CAMINHO_LOCK}.{base}", esperar_seg, intervalo_seg) as obtida:
        yield obtida


PORTAIS_COM_TRAVA = {"OLX": "olx", "DF Imóveis": "dfimoveis"}
ESPERA_PORTAL_SEG = 20 * 60  # quanto uma busca espera a outra sair do portal antes de pular ele nessa rodada


@contextmanager
def trava_portal(site: str, esperar_seg: float = ESPERA_PORTAL_SEG, intervalo_seg: float = 10):
    """`True` se pode visitar o portal agora. Portal sem trava dá sempre `True`. `False` =
    outro processo ainda está nele depois da espera: quem chama pula o portal nessa rodada
    (sem contar ausência de ninguém) em vez de visitar junto."""
    nome = PORTAIS_COM_TRAVA.get(site)
    if not nome:
        yield True
        return
    caminho = os.path.join(os.path.dirname(CAMINHO_LOCK), f".portal_{nome}.lock")
    with _trava(caminho, esperar_seg, intervalo_seg) as obtida:
        yield obtida


@contextmanager
def _trava(caminho: str, esperar_seg: float, intervalo_seg: float):
    import time

    limite = time.time() + esperar_seg
    # "a" em vez de "w": no Windows, truncar um arquivo que outro processo está
    # travando dá erro antes mesmo de chegar no _travar
    with open(caminho, "a") as f:
        while True:
            try:
                _travar(f)
                break
            except OSError:  # fcntl dá BlockingIOError, msvcrt dá PermissionError
                if time.time() >= limite:
                    yield False
                    return
                time.sleep(intervalo_seg)
        try:
            yield True
        finally:
            _destravar(f)

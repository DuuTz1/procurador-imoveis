"""Harness pesado: "todo anúncio que deveria aparecer está aparecendo, e certo?"

Procura anúncio ELEGÍVEL que ficou oculto (e o contrário: exibido que não deveria), em
cinco camadas independentes. As quatro primeiras não acessam site nenhum e não gravam
nos dados de produção (só leem os CSVs; o resto roda em pasta temporária):

  filtros   corpus de frases reais + variações automáticas (maiúsculas, acentos, texto
            neutro em volta...) contra filtros.motivo_exclusao — pega falso positivo
            (casa boa descartada) e falso negativo.
  pipeline  simula o ciclo de vida de anúncios no procurador/jobs/aluguel.py com portais falsos: novo,
            preço muda, teto muda, some, volta, detalhe falha, bloqueio, duplicado.
  base      invariantes linha a linha do anuncios.csv com a configuração de HOJE:
            exclusão que o filtro atual não confirma, ativo que deveria estar excluído,
            preço/quartos/cidade incoerentes, presença, duplicatas.
  pagina    gera a página a partir do CSV real e abre no Chromium: todo elegível vira
            card visível com os filtros padrão, dados do card = CSV, filtros particionam
            sem perder ninguém, mapa acompanha; compara também com a página servida.
  rede      (só com --rede) contraprova nos portais com consulta de formato diferente
            do pipeline: anúncio no ar que não está na base, que está como "removido",
            preço divergente; e relê a descrição de quem foi oculto por texto (pet /
            parte do imóvel) pra ver se o filtro ATUAL ainda confirma — com o trecho
            que disparou a regra, pra revisão humana.

    ./.venv/bin/python -m procurador.qualidade.harness_anuncios                 # 4 camadas offline
    ./.venv/bin/python -m procurador.qualidade.harness_anuncios --rede          # + portais (demora; OLX em lote pequeno)
    ./.venv/bin/python -m procurador.qualidade.harness_anuncios --so base,pagina
    ./.venv/bin/python -m procurador.qualidade.harness_anuncios --rede --limite-olx 15 --pausa-olx 12

Sai com código 1 se houver achado GRAVE. Relatório completo em relatorio_harness.md
(e .json). Descrições lidas ficam em harness_cache/ (não relê o que já leu em 3 dias).
"""
import argparse
import contextlib
import csv
import importlib
import io
import itertools
import json
import os
import random
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from procurador.nucleo import cidades
from procurador.nucleo import condominio
from procurador.nucleo import filtros
from procurador.nucleo import store
from procurador.nucleo import caminhos

DIR = Path(caminhos.pasta_dados())
CSV_ALUGUEL = DIR / "anuncios.csv"
CACHE = DIR / "harness_cache"
GRAVE, MEDIO, INFO = "GRAVE", "MÉDIO", "INFO"
ACHADOS: list[dict] = []
CONTAGEM = Counter()  # verificações executadas por camada

MOTIVO_PRECO = "acima do preço (aluguel + condomínio)"
MOTIVO_CIDADE = "cidade fora do que interessa"
MOTIVO_PARTE = "aluga só parte do imóvel"
MOTIVO_PET = "não aceita animais"
MOTIVO_REMOVIDO = "anúncio removido"
MOTIVOS_DE_TEXTO = {MOTIVO_PARTE, MOTIVO_PET}
MOTIVOS_DETERMINISTICOS = {MOTIVO_PRECO, MOTIVO_CIDADE, "não é casa", filtros.MOTIVO_PROPAGANDA}


def achado(gravidade, camada, codigo, mensagem, exemplos=()):
    ACHADOS.append({"gravidade": gravidade, "camada": camada, "codigo": codigo,
                    "mensagem": mensagem, "exemplos": [str(e) for e in exemplos][:25]})


def ok(camada, n=1):
    CONTAGEM[camada] += n


def _config():
    from procurador.nucleo import config as config_mod
    return config_mod.carregar()


def _motivo(r, descricao="", cfg=None):
    cfg = cfg or _config()
    return filtros.motivo_exclusao(
        r["titulo"], descricao, link=r["link"], cidade=r.get("cidade", ""),
        exigir_imovel_inteiro=cfg["exigir_imovel_inteiro"], exigir_aceita_pet=cfg["exigir_aceita_pet"],
        preco_num=r.get("preco_num") or 0, preco_max=cfg["preco_max"])


def _id(r):
    return f"{r['site']}:{r['id']}"


# =====================================================================================
# Camada 1 — filtros (corpus + variações)
# =====================================================================================

# Casas INTEIRAS / que aceitam ou não falam de pet: NÃO podem ser descartadas.
DEVE_MANTER = [
    "Casa 3 quartos, sozinha no lote, com quintal grande.",
    "Casa independente, é sozinha no lote. Aceita pet.",
    "Lote só para a casa, sem outras construções.",
    "Casa única no lote, portão eletrônico.",
    "Sobrado com 3 suítes no pavimento superior e sala no térreo.",
    "Cozinha integrada na parte superior, área de lazer na parte inferior.",
    "Área gourmet localizada na parte superior da casa.",
    "Casa de 2 pavimentos: térreo com sala e cozinha, andar superior com 3 quartos.",
    "No piso superior ficam os quartos; no piso inferior, garagem para 3 carros.",
    "Suíte master no andar de cima com varanda.",
    "Churrasqueira nos fundos, quintal amplo.",
    "Quintal nos fundos com área de serviço coberta.",
    "Área de serviço nos fundos e garagem na frente.",
    "Edícula nos fundos com banheiro, ótima para escritório.",
    "Casa de esquina, fundo para área verde.",
    "Aceita pet. Quintal grande para cachorro.",
    "Aceitamos animais de pequeno porte.",
    "Pet friendly! Ótima para quem tem gato ou cachorro.",
    "Permitido animais de estimação.",
    "Pode ter pet, o quintal é todo murado.",
    "Não tem condomínio, pode ter pet.",
    "Não exige fiador. Aceita animais.",
    "Não aceitamos cheque. Aceitamos pets.",
    "Sem fiador! Aceita pet.",
    "Sem condomínio. Pet é bem-vindo.",
    "Cuidado com animais peçonhentos na região.",
    "Região com animais silvestres, próximo ao parque.",
    "Canil nos fundos para seus cães.",
    "Não aceita pet de grande porte, apenas de pequeno porte.",
    "Não aceitamos animais de grande porte.",
    "Não é permitido cachorro de médio e grande porte.",
    "Animais de grande porte não são aceitos.",
    "Não aceita cães grandes, só de pequeno porte.",
    "Não perca essa oportunidade! Aceita animais.",
    "Não precisa de reforma. Animais são permitidos.",
    "Casa em condomínio fechado com portaria 24h.",
    "Condomínio com área de lazer compartilhada: piscina e quadra.",
    "Lote de 400m², casa de 180m².",
    "Rua sem saída, muito tranquila.",
    "Casa com acesso a duas ruas.",
    "Fácil acesso ao metrô e ao comércio.",
    "Imóvel térreo, sem escadas, ideal para idosos.",
    "Casa térrea com 3 quartos sendo 1 suíte.",
    "Casa na parte alta da cidade, vista livre.",
    "Sala ampla, cozinha planejada, 3 quartos, 2 banheiros, garagem coberta para 2 carros.",
    "Não aceita fiador, somente seguro fiança ou caução.",
    "Garagem para 2 carros no mesmo nível da rua.",
    "Portão independente para pedestres e para carros.",
    "Hidrômetro e relógio de luz individuais.",
    "Parte da mobília fica no imóvel (armários e fogão).",
    "Excelente localização: próximo a escolas, mercados e parada de ônibus.",
    "Reformada, pintura nova, piso em porcelanato em toda a parte interna.",
    "Parte externa com jardim e varanda.",
]

# Não é o imóvel inteiro / não aceita pet: TEM que descartar. (frase, motivo esperado)
DEVE_EXCLUIR = [
    ("Obs: Não é sozinha no lote", MOTIVO_PARTE),
    ("Casa 3 quartos. Não é sozinho no lote.", MOTIVO_PARTE),
    ("Duas casas no lote, essa é a da frente!", MOTIVO_PARTE),
    ("São 2 casas no lote, cada uma com sua entrada.", MOTIVO_PARTE),
    ("Lote compartilhado com outra família.", MOTIVO_PARTE),
    ("No terreno há duas casas independentes. Esta casa fica em cima.", MOTIVO_PARTE),
    ("Imóvel composto por duas casas independentes no mesmo lote.", MOTIVO_PARTE),
    ("Casa nos fundos do lote, entrada independente.", MOTIVO_PARTE),
    ("Casa de fundos com 3 quartos.", MOTIVO_PARTE),
    ("Alugo a casa dos fundos.", MOTIVO_PARTE),
    ("Possui outra residência no mesmo lote.", MOTIVO_PARTE),
    ("Compartilha o lote com a casa do proprietário.", MOTIVO_PARTE),
    ("Alugo parte de cima de um sobrado.", MOTIVO_PARTE),
    ("Aluga-se somente o andar superior.", MOTIVO_PARTE),
    ("SOMENTE A PARTE DO 1° ANDAR, COM ENTRADA INDEPENDENTE", MOTIVO_PARTE),
    ("Imóvel localizado no andar superior, com 85m2.", MOTIVO_PARTE),
    ("Parte térrea de um sobrado, porém independente.", MOTIVO_PARTE),
    ("Casa (parte superior) com 3 quartos.", MOTIVO_PARTE),
    ("Aluguel apenas do térreo.", MOTIVO_PARTE),
    ("Não aceito pet.", MOTIVO_PET),
    ("Não aceita animais.", MOTIVO_PET),
    ("NÃO ACEITA PET!!", MOTIVO_PET),
    ("Não aceitamos animais de estimação.", MOTIVO_PET),
    ("Não será permitido animais.", MOTIVO_PET),
    ("Não é permitido pet.", MOTIVO_PET),
    ("Proibido animais.", MOTIVO_PET),
    ("Sem pet.", MOTIVO_PET),
    ("Não se aceita cachorro.", MOTIVO_PET),
    ("Animais não são aceitos.", MOTIVO_PET),
    ("Pets não permitidos.", MOTIVO_PET),
    ("Proprietário não aceita cães nem gatos.", MOTIVO_PET),
    ("Obs: não pode animais.", MOTIVO_PET),
    ("Não aceita pet de pequeno porte nem de grande porte.", MOTIVO_PET),
    ("Não aceita animais de nenhum porte.", MOTIVO_PET),
]

# (título, link, motivo esperado ou "" se deve passar) — regras que olham só título/link
TITULOS = [
    ("Apartamento 3 quartos no Guará", "", "não é casa"),
    ("Kitnet mobiliada", "", "não é casa"),
    ("Casa 3 quartos ao lado de apartamento modelo", "", ""),
    ("Casa 3 quartos", "https://www.zapimoveis.com.br/imovel/aluguel-apartamento-3-quartos-x-id-1/", "não é casa"),
    ("Casa 3 quartos", "https://www.zapimoveis.com.br/imovel/aluguel-casa-de-condominio-3-quartos-x-id-1/", ""),
    ("Compre sua casa parcelada", "", filtros.MOTIVO_PROPAGANDA),
    ("Saia do aluguel", "", filtros.MOTIVO_PROPAGANDA),
    ("Vendo casa no P Sul (parcelado)", "", ""),
    ("Casa 3 quartos, realize o sonho da casa própria", "", ""),
    ("Sobrado 4 quartos Vicente Pires", "", ""),
    ("ALUGA-SE CASA 3 QTS GAMA LESTE", "", ""),
    ("Casa de condomínio 3 quartos", "", ""),
    ("Studio de dança + casa 3 quartos", "", "não é casa"),  # limitação conhecida: título começa com "studio"
]

NEUTROS = [
    "Sala ampla e cozinha planejada.", "3 quartos sendo 1 suíte.", "Garagem coberta para 2 carros.",
    "Próximo a escolas e comércio.", "Valor do aluguel R$ 2.800.", "Agende sua visita pelo WhatsApp.",
    "IPTU incluso.", "Imóvel reformado, pintura nova.", "Disponível para locação imediata.",
]


def _variacoes(frase, rnd):
    """Reescritas que NÃO mudam o sentido: o veredito do filtro tem que ser o mesmo."""
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", frase) if not unicodedata.combining(c))
    a, b = rnd.choice(NEUTROS), rnd.choice(NEUTROS)
    return {
        "original": frase,
        "maiúsculas": frase.upper(),
        "minúsculas": frase.lower(),
        "sem acento": sem_acento,
        "neutro antes": f"{a} {frase}",
        "neutro depois": f"{frase} {b}",
        "neutro em volta": f"{a} {frase} {b}",
        "quebras de linha": f"{a}\n\n{frase}\n{b}",
        "com marcador": f"{a}\n- {frase}\n- {b}",
        "espaços extras": re.sub(r" ", "  ", frase),
        "com emoji": f"🏠 {frase} ✅",
        "em lista com ;": f"{a.rstrip('.')}; {frase.rstrip('.')}; {b}",
    }


def camada_filtros(args):
    c = "filtros"
    rnd = random.Random(20261112)
    cfg = {"exigir_imovel_inteiro": True, "exigir_aceita_pet": True, "preco_max": 4000}
    base = {"titulo": "Casa 3 quartos", "link": "https://exemplo/casa-1", "cidade": "Gama", "preco_num": "3000"}

    def veredito(desc, titulo=None, link=None):
        r = dict(base, titulo=titulo or base["titulo"], link=link if link is not None else base["link"])
        return _motivo(r, desc, cfg)

    fp, fn = defaultdict(list), defaultdict(list)
    for frase in DEVE_MANTER:
        for nome, texto in _variacoes(frase, rnd).items():
            ok(c)
            if (m := veredito(texto)):
                fp[frase].append(f"[{nome}] -> {m}")
    for frase, esperado in DEVE_EXCLUIR:
        for nome, texto in _variacoes(frase, rnd).items():
            ok(c)
            if (m := veredito(texto)) != esperado:
                fn[frase].append(f"[{nome}] -> {m or 'PASSOU'} (esperado {esperado})")
    for frase, itens in fp.items():
        achado(GRAVE, c, "falso-positivo", f"casa boa seria DESCARTADA: {frase!r}", itens)
    for frase, itens in fn.items():
        achado(MEDIO, c, "falso-negativo", f"deveria ser descartado e passa: {frase!r}", itens)

    # combinações: frase boa + frase boa nunca vira exclusão (regex que "atravessa" frases).
    # Em linhas separadas ou com ponto é GRAVE; coladas sem pontuação nenhuma é limitação
    # conhecida (nem uma pessoa separa "…na parte inferior Casa 3 quartos" com certeza).
    atravessa, coladas = [], []
    for x, y in itertools.permutations(DEVE_MANTER, 2):
        for sep, destino in (("\n", atravessa), (". ", atravessa), ("\n- ", atravessa), (" ", coladas)):
            ok(c)
            if (m := veredito(x.rstrip(".") + sep + y)):
                destino.append(f"{x!r} + {sep!r} + {y!r} -> {m}")
    if atravessa:
        achado(GRAVE, c, "falso-positivo-combinado",
               f"{len(atravessa)} combinação(ões) de duas frases inofensivas viram exclusão (regex atravessando frases)", atravessa)
    if coladas:
        achado(INFO, c, "limite-sem-pontuacao",
               f"{len(coladas)} combinação(ões) de frases inofensivas COLADAS sem pontuação nem quebra de linha viram exclusão (limitação conhecida)", coladas)

    for titulo, link, esperado in TITULOS:
        ok(c)
        if (m := veredito("", titulo, link)) != esperado:
            achado(GRAVE if not esperado else MEDIO, c, "titulo", f"título {titulo!r} link {link!r}: esperado {esperado or 'passar'}, deu {m or 'passar'}")

    # preço e cidade
    for preco, esperado in ((3999, ""), (4000, ""), (4001, MOTIVO_PRECO), (0, "")):
        ok(c)
        if (m := _motivo(dict(base, preco_num=str(preco)), "", cfg)) != esperado:
            achado(GRAVE, c, "preco", f"teto 4000, preço {preco}: esperado {esperado or 'passar'}, deu {m or 'passar'}")
    for cidade in sorted(filtros.CIDADES_EXCLUIDAS):
        ok(c)
        if _motivo(dict(base, cidade=cidade), "", cfg) != MOTIVO_CIDADE:
            achado(GRAVE, c, "cidade", f"cidade excluída {cidade} não foi descartada")
    for cidade in ("Gama", "Novo Gama", "Brasília", "Taguatinga", "Santa Maria DF", ""):
        ok(c)
        if cidade not in filtros.CIDADES_EXCLUIDAS and _motivo(dict(base, cidade=cidade), "", cfg):
            achado(GRAVE, c, "cidade", f"cidade {cidade!r} foi descartada sem estar na lista")

    # configuração desligada não pode descartar por texto
    livre = dict(cfg, exigir_imovel_inteiro=False, exigir_aceita_pet=False)
    for frase, _ in DEVE_EXCLUIR:
        ok(c)
        if (m := _motivo(base, frase, livre)):
            achado(GRAVE, c, "config", f"com exigências desligadas, {frase!r} ainda é descartado: {m}")


# =====================================================================================
# Camada 2 — pipeline simulado (procurador/jobs/aluguel.py com portais falsos, em pasta temporária)
# =====================================================================================

class PortalFalso:
    """Imita um módulo de scraper: SITE, buscar_anuncios, buscar_detalhe, ULTIMA_BUSCA_COMPLETA."""

    def __init__(self, site="Falso"):
        self.SITE = site
        self.ULTIMA_BUSCA_COMPLETA = True
        self.lista: list[dict] = []
        self.detalhes: dict[str, dict] = {}
        self.erro_busca = None

    def anuncio(self, i, preco=3000, quartos=3, titulo=None, cidade="Gama", **extra):
        return {"id": str(i), "site": self.SITE, "titulo": titulo or f"Casa {i}", "preco": f"R$ {preco:,}".replace(",", "."),
                "preco_num": preco, "localizacao": f"Brasília, {cidade}", "cidade": cidade, "area_m2": "120",
                "quartos": str(quartos), "banheiros": "2", "link": f"https://falso/casa-{i}", "imagem": "", **extra}

    def buscar_anuncios(self, preco_max, quartos_min, **_):
        if self.erro_busca:
            raise self.erro_busca
        return [dict(a) for a in self.lista if a["preco_num"] <= preco_max and int(a["quartos"]) >= quartos_min]

    def buscar_detalhe(self, link):
        return dict(self.detalhes.get(link, {"fotos": ["f.jpg"], "descricao": "Casa boa.", "bloqueado": False, "condominio": 0}))


@contextlib.contextmanager
def _main_isolado(preco_max=4000):
    """procurador/jobs/aluguel.py apontando pra um CSV temporário, sem dormir e sem registrar em produção."""
    from procurador.nucleo import execucoes
    from procurador.jobs import aluguel as main
    with tempfile.TemporaryDirectory() as tmp:
        guardado = (main.CAMINHO_CSV, main.PRECO_MAX, execucoes.CAMINHO, main.time.sleep, list(main.FALHAS))
        main.CAMINHO_CSV = os.path.join(tmp, "anuncios.csv")
        main.PRECO_MAX = preco_max
        execucoes.CAMINHO = os.path.join(tmp, "execucoes.jsonl")
        main.time.sleep = lambda s: None
        from procurador.jobs import notificar  # teste nunca manda aviso de verdade pro Telegram
        config_avisos, notificar.CAMINHO_CONFIG = notificar.CAMINHO_CONFIG, os.path.join(tmp, "sem-avisos.json")
        try:
            yield main
        finally:
            notificar.CAMINHO_CONFIG = config_avisos
            main.CAMINHO_CSV, main.PRECO_MAX, execucoes.CAMINHO, main.time.sleep = guardado[:4]
            main.FALHAS[:] = guardado[4]


def _rodar(main, portal, limite=50):
    with contextlib.redirect_stdout(io.StringIO()):
        main.processar_site_simples(portal, limite_fotos=limite)
    return {r["id"]: r for r in store.carregar_todos(main.CAMINHO_CSV)}


def camada_pipeline(args):
    c = "pipeline"

    def cenario(nome, gravidade, condicao, detalhe=""):
        ok(c)
        if not condicao:
            achado(gravidade, c, "cenario", nome, [detalhe] if detalhe else ())

    # 1) ciclo básico
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1), p.anuncio(2, preco=3900), p.anuncio(3), p.anuncio(3)]  # 3 repetido na busca
        p.detalhes["https://falso/casa-2"] = {"fotos": ["f"], "descricao": "Casa.", "bloqueado": False, "condominio": 300}
        b = _rodar(main, p)
        cenario("anúncio novo elegível aparece ativo após a 1ª execução", GRAVE, b["1"]["excluido"] == "" and b["1"]["detalhe_ok"] == "1", b["1"])
        cenario("anúncio repetido na mesma busca vira uma linha só", GRAVE, len(b) == 3, sorted(b))
        cenario("aluguel 3.900 + condomínio 300 passa do teto 4.000 e é descartado por preço", MEDIO, b["2"]["excluido"] == MOTIVO_PRECO, b["2"])

        # 2) o anunciante baixa o aluguel: total volta a caber no teto -> tem que reaparecer
        p.lista[1] = p.anuncio(2, preco=3500)
        b = _rodar(main, p)
        cenario("aluguel caiu (3.900 -> 3.500) num anúncio descartado por preço: tem que reaparecer com o preço novo",
                GRAVE, b["2"]["excluido"] == "" and int(float(b["2"]["preco_num"])) == 3800, {k: b["2"][k] for k in ("excluido", "preco", "preco_num", "preco_aluguel", "condominio")})

        # 3) o anunciante sobe o aluguel de um anúncio ativo: o card tem que mostrar o preço novo
        p.lista[0] = p.anuncio(1, preco=3700)
        b = _rodar(main, p)
        cenario("aluguel subiu (3.000 -> 3.700) num anúncio ativo: o preço exibido tem que acompanhar",
                GRAVE, int(float(b["1"]["preco_num"])) == 3700 and b["1"]["preco"] == "R$ 3.700", {k: b["1"][k] for k in ("preco", "preco_num", "preco_aluguel", "condominio")})

    # 4) o teto sobe na configuração: descartado por preço que agora cabe tem que voltar
    with _main_isolado(preco_max=3800) as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1, preco=3600)]
        p.detalhes["https://falso/casa-1"] = {"fotos": ["f"], "descricao": "Casa.", "bloqueado": False, "condominio": 300}
        b = _rodar(main, p)
        cenario("(preparo) 3.600 + 300 > teto 3.800: descartado por preço", MEDIO, b["1"]["excluido"] == MOTIVO_PRECO, b["1"])
        main.PRECO_MAX = 4000
        b = _rodar(main, p)
        cenario("teto subiu de 3.800 para 4.000: anúncio de total 3.900 descartado por preço tem que reaparecer",
                GRAVE, b["1"]["excluido"] == "", {k: b["1"][k] for k in ("excluido", "preco_num", "detalhe_ok")})
        main.PRECO_MAX = 3800
        b = _rodar(main, p)
        cenario("teto desceu de volta para 3.800: anúncio de total 3.900 tem que sair de novo", GRAVE, b["1"]["excluido"] == MOTIVO_PRECO, b["1"]["excluido"])

    # 5) presença: some, volta, busca incompleta, bloqueio
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(i) for i in range(1, 9)]
        _rodar(main, p)
        todos = list(p.lista)
        p.lista = todos[1:]
        b = _rodar(main, p)
        cenario("1 busca sem o anúncio NÃO remove (pode ser instabilidade)", GRAVE, b["1"]["excluido"] == "", b["1"]["excluido"])
        b = _rodar(main, p)
        cenario("2 buscas completas seguidas sem o anúncio: removido", MEDIO, b["1"]["excluido"] == MOTIVO_REMOVIDO, b["1"]["excluido"])
        p.lista = todos
        p.detalhes["https://falso/casa-1"] = {"fotos": ["f"], "descricao": "Agora: não aceita pet.", "bloqueado": False, "condominio": 0}
        b = _rodar(main, p)
        cenario("anúncio removido que volta à busca é restaurado e a descrição é relida", GRAVE,
                b["1"]["excluido"] == MOTIVO_PET, b["1"]["excluido"])
        # busca incompleta / vazia / pela metade não pode remover ninguém
        for nome, lista, completa in (("marcada incompleta", todos[:1], False), ("vazia", [], True), ("com menos da metade", todos[:3], True)):
            p.lista, p.ULTIMA_BUSCA_COMPLETA = lista, completa
            for _ in range(3):
                b = _rodar(main, p)
            vivos = [i for i in map(str, range(2, 9)) if b[i]["excluido"] == ""]
            cenario(f"3 buscas seguidas {nome}: ninguém é dado como removido", GRAVE, len(vivos) == 7, {i: b[i]["excluido"] for i in b})
        # ...mas se o scraper CONFERIU o total declarado pelo site, busca vazia é verdade
        q = PortalFalso("Conferido")
        q.lista = [q.anuncio(1)]
        _rodar(main, q)
        q.lista, q.ULTIMA_BUSCA_CONFIRMADA = [], True
        for _ in range(2):
            bq = _rodar(main, q)
        cenario("busca vazia CONFIRMADA pelo total do site: o anúncio que saiu é removido (não fica exibido pra sempre)", GRAVE,
                [r for r in store.carregar_todos(main.CAMINHO_CSV) if r["site"] == "Conferido"][0]["excluido"] == MOTIVO_REMOVIDO)
        p.lista, p.ULTIMA_BUSCA_COMPLETA = todos, True
        # exceção na busca não derruba nem remove
        p.erro_busca = RuntimeError("site fora do ar")
        b = _rodar(main, p)
        p.erro_busca = None
        cenario("exceção na busca do portal: nenhum anúncio removido", GRAVE,
                all(b[str(i)]["excluido"] == "" for i in range(2, 9)), {i: b[i]["excluido"] for i in b})

    # 6) detalhe que falha / bloqueia: anúncio continua visível e pendente, nunca "checado"
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1), p.anuncio(2), p.anuncio(3)]
        p.detalhes["https://falso/casa-1"] = {"fotos": [], "descricao": "", "bloqueado": False}
        p.detalhes["https://falso/casa-2"] = {"fotos": [], "descricao": "", "bloqueado": True}
        b = _rodar(main, p)
        cenario("página de detalhe vazia: anúncio continua visível e pendente (não marcado como checado)", GRAVE,
                b["1"]["excluido"] == "" and b["1"]["detalhe_ok"] != "1" and b["1"]["condominio"] == "", b["1"])
        cenario("portal bloqueou o detalhe: anúncio continua visível e pendente", GRAVE,
                b["2"]["excluido"] == "" and b["2"]["detalhe_ok"] != "1", b["2"])
        p.detalhes["https://falso/casa-1"] = {"fotos": ["f"], "descricao": "Não é sozinha no lote.", "bloqueado": False, "condominio": None}
        del p.detalhes["https://falso/casa-2"]
        b = _rodar(main, p)
        cenario("na execução seguinte o detalhe carrega e o filtro de texto é aplicado", GRAVE,
                b["1"]["excluido"] == MOTIVO_PARTE and b["2"]["detalhe_ok"] == "1" and b["2"]["excluido"] == "", (b["1"]["excluido"], b["2"]["detalhe_ok"]))

    # 7) quartos / cidade / título mudam no portal
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1, cidade="Santa Maria"), p.anuncio(2, titulo="Apartamento 3 quartos")]
        b = _rodar(main, p)
        cenario("(preparo) cidade excluída e 'não é casa' descartados na entrada", MEDIO,
                b["1"]["excluido"] == MOTIVO_CIDADE and b["2"]["excluido"] == "não é casa", (b["1"]["excluido"], b["2"]["excluido"]))
        p.lista = [p.anuncio(1, cidade="Gama"), p.anuncio(2, titulo="Casa 3 quartos")]
        b = _rodar(main, p)
        cenario("o portal corrigiu a cidade (Santa Maria -> Gama): anúncio tem que reaparecer", MEDIO,
                b["1"]["excluido"] == "" and b["1"]["cidade"] == "Gama", {k: b["1"][k] for k in ("excluido", "cidade", "localizacao")})
        cenario("o portal corrigiu o título (Apartamento -> Casa): anúncio tem que reaparecer", MEDIO,
                b["2"]["excluido"] == "", {k: b["2"][k] for k in ("excluido", "titulo")})

    # 7a) condomínio: erro do anunciante (igual ao aluguel) e correção posterior
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1, preco=3000), p.anuncio(2, preco=3000)]
        p.detalhes["https://falso/casa-1"] = {"fotos": ["f"], "descricao": "Casa.", "bloqueado": False, "condominio": 3000}
        p.detalhes["https://falso/casa-2"] = {"fotos": ["f"], "descricao": "Casa.", "bloqueado": False, "condominio": 1500}
        b = _rodar(main, p)
        cenario("condomínio IGUAL ao aluguel (anunciante digitou o aluguel no campo errado) não dobra o preço nem oculta: fica como custo pendente",
                GRAVE, b["1"]["excluido"] == "" and int(float(b["1"]["preco_num"])) == 3000 and b["1"]["condominio"] == "", {k: b["1"][k] for k in ("excluido", "preco_num", "condominio", "condominio_status")})
        cenario("(preparo) aluguel 3.000 + condomínio 1.500 > teto: oculto por preço", MEDIO, b["2"]["excluido"] == MOTIVO_PRECO, b["2"]["excluido"])
        # o anunciante corrige o condomínio para 0: o anúncio oculto tem que ser relido e voltar
        p.detalhes["https://falso/casa-2"]["condominio"] = 0
        b = _rodar(main, p)
        cenario("anunciante corrigiu o condomínio (1.500 -> 0) de um anúncio oculto por preço: tem que ser relido e reaparecer",
                GRAVE, b["2"]["excluido"] == "" and int(float(b["2"]["preco_num"])) == 3000, {k: b["2"][k] for k in ("excluido", "preco_num", "condominio", "detalhe_ok")})
        p.detalhes["https://falso/casa-2"]["condominio"] = 1500
        lidas = []
        original = p.buscar_detalhe
        p.buscar_detalhe = lambda link: (lidas.append(link), original(link))[1]
        _rodar(main, p); _rodar(main, p)
        cenario("releitura do condomínio de quem está oculto respeita o intervalo (não relê a cada busca)", MEDIO, len(lidas) <= 1, lidas)

    # 7b) o endereço do anúncio muda no portal (Chaves na Mão põe o preço no link)
    with _main_isolado() as main:
        p = PortalFalso()
        p.lista = [p.anuncio(1)]
        p.detalhes["https://falso/casa-1"] = {"fotos": [], "descricao": "", "bloqueado": False}  # link antigo: página vazia
        _rodar(main, p)
        p.lista = [p.anuncio(1, preco=2800, link="https://falso/casa-1-RS2800")]
        p.detalhes["https://falso/casa-1-RS2800"] = {"fotos": ["f"], "descricao": "Não aceita pet.", "bloqueado": False, "condominio": 0}
        b = _rodar(main, p)
        cenario("link do anúncio mudou no portal: a base passa a usar o novo e a descrição é lida", GRAVE,
                b["1"]["link"].endswith("RS2800") and b["1"]["excluido"] == MOTIVO_PET and int(float(b["1"]["preco_num"])) == 2800,
                {k: b["1"][k] for k in ("link", "excluido", "preco_num", "detalhe_ok")})

    # 7c) DF Imóveis: desafio anti-robô -> espera crescente, sem insistir; e importação manual
    from procurador.portais import dfimoveis_scraper as df
    with _main_isolado() as main, tempfile.TemporaryDirectory() as tmp2:
        guard = (df.ARQUIVO_BLOQUEIO, df._navegador, df._navegar, df.time.sleep)
        df.ARQUIVO_BLOQUEIO = os.path.join(tmp2, "bloqueio.json")
        chamadas = []

        @contextlib.contextmanager
        def navegador_falso():
            yield object()

        def desafio(pg, url):
            chamadas.append(url)
            return 403, "Just a moment...", "<html></html>", url
        df._navegador, df._navegar = navegador_falso, desafio
        df.time.sleep = lambda s: None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                r1 = df.buscar_anuncios(4000, 3)
                n1 = len(chamadas)
                r2 = df.buscar_anuncios(4000, 3)
                d = df.buscar_detalhe("https://www.dfimoveis.com.br/x-1")
            cenario("DF Imóveis com desafio anti-robô: 1 pedido só, busca marcada incompleta, sem repetição", GRAVE,
                    r1 == [] and n1 == 1 and df.ULTIMA_BUSCA_COMPLETA is False, (r1, n1, df.ULTIMA_BUSCA_COMPLETA))
            cenario("DF Imóveis em espera: a busca seguinte e o detalhe nem tocam no site", GRAVE,
                    r2 == [] and len(chamadas) == 1 and d["bloqueado"] is True, (len(chamadas), d))
            est = df.estado_bloqueio()
            cenario("DF Imóveis: depois da espera tenta de novo, e a espera cresce a cada bloqueio seguido", MEDIO,
                    not df.em_espera(datetime.now() + timedelta(hours=7)) and est.get("seguidos") == 1, est)

            # o site volta a atender o navegador: a busca lê as páginas e o bloqueio é liberado
            def card_df(i, preco, quartos=3):
                return (f'<a class="imovel-card" href="/imovel/casa-{quartos}-quartos-aluguel-gama-df-{i}"><h2>Quadra {i}, SETOR LESTE, GAMA</h2>'
                        f'<div itemprop="price"><strong>{preco}</strong></div><div class="imovel-feature"><div>{quartos} Quartos</div><div>120 m²</div></div></a>')

            def atende(pg, url):
                q = re.search(r"quartos=(\d)", url).group(1)
                pag = int(re.search(r"pagina=(\d+)", url).group(1))
                corpo = "".join(card_df(int(q) * 100 + pag * 10 + k, "3.000", int(q)) for k in range(2)) if pag <= 2 else ""
                return 200, "Casas para alugar", f"<html><body>{corpo}</body></html>", url
            df._navegar = atende
            with contextlib.redirect_stdout(io.StringIO()):
                r3 = df.buscar_anuncios(4000, 3) if not df.em_espera(datetime.now()) else None
                os.remove(df.ARQUIVO_BLOQUEIO)
                r3 = df.buscar_anuncios(4000, 3)
            cenario("DF Imóveis atendendo o navegador: lê todas as páginas de 3, 4 e 5 quartos, busca completa, bloqueio liberado", GRAVE,
                    len(r3) == 12 and df.ULTIMA_BUSCA_COMPLETA is True and not df.estado_bloqueio(), (len(r3 or []), df.ULTIMA_BUSCA_COMPLETA))
            df._navegar = desafio

            # importação manual de páginas salvas (busca parcial: ninguém é removido)
            from procurador.jobs import importar_dfimoveis as imp
            pasta = Path(tmp2) / "importar"
            pasta.mkdir()

            def card(i, preco, quartos=3):
                return (f'<a class="imovel-card" href="/imovel/casa-{quartos}-quartos-aluguel-gama-df-{i}"><h2>Quadra {i}, SETOR LESTE, GAMA</h2>'
                        f'<p class="text-uppercase">Casa {i}</p><div itemprop="price"><strong>{preco}</strong></div>'
                        f'<div class="imovel-feature"><div>{quartos} Quartos</div><div>120 m²</div></div><img src="f{i}.jpg"></a>')
            (pasta / "busca1.html").write_text("<html><body>" + card(101, "3.000") + card(102, "4.500") + card(103, "2.000", 2) + card(104, "2.500") + "</body></html>", encoding="utf-8")
            (pasta / "anuncio104.html").write_text('<html><head><link rel="canonical" href="https://www.dfimoveis.com.br/imovel/casa-3-quartos-aluguel-gama-df-104"></head>'
                                                   '<body><input id="valorCondominio" value="200,00"><input id="descricaoDoImovel" value="Casa boa.&lt;br&gt;Não é sozinha no lote."></body></html>', encoding="utf-8")
            (pasta / "outra-coisa.html").write_text("<html><body>nada</body></html>", encoding="utf-8")
            base_antes = store.carregar_todos(main.CAMINHO_CSV) if os.path.exists(main.CAMINHO_CSV) else []
            from procurador.web import gerar_pagina as gp
            guard_gp = imp.gerar_pagina
            imp.gerar_pagina = lambda: None
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    res = imp.importar(pasta)
            finally:
                imp.gerar_pagina = guard_gp
            b = {r["id"]: r for r in store.carregar_todos(main.CAMINHO_CSV)}
            cenario("importação manual do DF Imóveis: salva só quem cabe em preço/quartos", GRAVE,
                    set(b) == {"101", "104"} and b["101"]["excluido"] == "" and b["101"]["cidade"] == "Gama", {k: (v["excluido"], v["cidade"]) for k, v in b.items()})
            cenario("importação manual: página do anúncio salva aplica descrição e condomínio", GRAVE,
                    b.get("104", {}).get("excluido") == MOTIVO_PARTE and b["104"]["condominio"] == "200", b.get("104"))
            cenario("importação manual: arquivos lidos vão para processados/ e o que não é do portal fica", MEDIO,
                    sorted(x.name for x in (pasta / "processados").glob("*")) == ["anuncio104.html", "busca1.html"] and (pasta / "outra-coisa.html").exists())
        finally:
            df.ARQUIVO_BLOQUEIO, df._navegador, df._navegar, df.time.sleep = guard

    # 7d) VENDA: preço/link que mudam no portal chegam à base; busca vazia confirmada remove
    from procurador.nucleo import execucoes
    from procurador.jobs import venda as mv
    with tempfile.TemporaryDirectory() as tmp3:
        guard = (mv.CAMINHO_CSV, mv.time.sleep)
        mv.CAMINHO_CSV, mv.time.sleep = os.path.join(tmp3, "venda.csv"), (lambda s: None)
        try:
            v = PortalFalso("FalsoVenda")
            v.buscar_anuncios = lambda preco_max, quartos_min, **k: [dict(a) for a in v.lista]
            v.lista = [v.anuncio(1, preco=450000), v.anuncio(2, preco=500000, titulo="Apartamento 3 quartos")]
            v.detalhes["https://falso/casa-1"] = {"fotos": [], "descricao": "", "bloqueado": False}

            def rodar_venda():
                with contextlib.redirect_stdout(io.StringIO()):
                    mv.processar_site_simples(v, limite_fotos=10, tipo_imovel="casa")
                return {r["id"]: r for r in store.carregar_todos(mv.CAMINHO_CSV)}
            b = rodar_venda()
            v.lista = [v.anuncio(1, preco=430000, link="https://falso/casa-1-RS430000"), v.anuncio(2, preco=500000, titulo="Casa 3 quartos")]
            b = rodar_venda()
            cenario("venda: preço e link que mudam no portal são atualizados na base", GRAVE,
                    int(float(b["1"]["preco_num"])) == 430000 and b["1"]["link"].endswith("RS430000") and "430" in b["1"]["preco"],
                    {k: b["1"][k] for k in ("preco", "preco_num", "link")})
            cenario("venda: título corrigido no portal (Apartamento -> Casa) faz o anúncio reaparecer", MEDIO, b["2"]["excluido"] == "", b["2"]["excluido"])
            v.lista, v.ULTIMA_BUSCA_CONFIRMADA = [], True
            for _ in range(2):
                b = rodar_venda()
            cenario("venda: busca vazia confirmada pelo total do site remove quem saiu", GRAVE, b["1"]["excluido"] == MOTIVO_REMOVIDO, b["1"]["excluido"])
            v.lista, v.ULTIMA_BUSCA_CONFIRMADA = [v.anuncio(9, preco=300000)], False
            rodar_venda()
            v.lista = []
            for _ in range(3):
                b = rodar_venda()
            cenario("venda: busca vazia NÃO confirmada não remove ninguém", GRAVE, b["9"]["excluido"] == "", b["9"]["excluido"])
        finally:
            mv.CAMINHO_CSV, mv.time.sleep = guard

    # 7e) verificação de existência das páginas (casos colhidos nos portais em 12/11/2026)
    from procurador.jobs import verificar_paginas as vp
    longo = "x" * 800
    casos = [
        ("OLX", "https://df.olx.com.br/a-1", 410, "https://df.olx.com.br/a-1", "Anúncio não encontrado | OLX", longo, vp.NAO_EXISTE),
        ("OLX", "https://df.olx.com.br/a-1", 200, "https://df.olx.com.br/a-1", "Casa 3 quartos para alugar - Gama", longo, vp.EXISTE),
        ("OLX", "https://df.olx.com.br/a-1", 403, "https://df.olx.com.br/a-1", "Attention Required! | Cloudflare", "x", vp.BLOQUEADO),
        ("ZAP Imóveis", "https://www.zapimoveis.com.br/imovel/x-id-1/", 404, "https://www.zapimoveis.com.br/imovel/x-id-1/", "", "", vp.NAO_EXISTE),
        ("ZAP Imóveis", "https://www.zapimoveis.com.br/imovel/x-id-1/", 200, "https://www.zapimoveis.com.br/imovel/x-id-1/", "", "Essa página não está mais disponível " + longo, vp.NAO_EXISTE),
        ("WImóveis", "https://www.wimoveis.com.br/propriedades/x-1.html", 410, "https://www.wimoveis.com.br/propriedades/x-1.html", "Casa para aluguel", "Este anúncio não está mais publicado", vp.NAO_EXISTE),
        ("Chaves na Mão", "https://www.chavesnamao.com.br/imovel/x/id-1/", 200, "https://www.chavesnamao.com.br/imovel/x/id-1/", "Casa com 3 quartos", longo + " esta página foi vendido/alugado ou está indisponível", vp.NAO_EXISTE),
        ("Chaves na Mão", "https://www.chavesnamao.com.br/imovel/x/id-1/", 200, "https://www.chavesnamao.com.br/imovel/x/id-1/", "Classificados de imóveis, carros e motos", longo, vp.INDETERMINADO),
        ("Chaves na Mão", "https://www.chavesnamao.com.br/imovel/x/id-1/", 200, "https://www.chavesnamao.com.br/imovel/x/id-1/", "Casa com 3 quartos na QNO 13", longo, vp.EXISTE),
        ("Netimóveis", "https://www.netimoveis.com/imovel/x/1", 404, "https://www.netimoveis.com/imovel/x/1", "Este imóvel não está mais disponível | Netimóveis", longo, vp.NAO_EXISTE),
        ("Invicta Imóveis", "https://www.invictaimoveis.com.br/imovel/casa-1", 200, "https://www.invictaimoveis.com.br/", "Unidade Invicta", longo, vp.NAO_EXISTE),
        ("QuintoAndar", "https://www.quintoandar.com.br/imovel/1/alugar", 200, "https://www.quintoandar.com.br/indisponivel/1/alugar", "Imóvel indisponível - QuintoAndar", "x", vp.NAO_EXISTE),
        ("QuintoAndar", "https://www.quintoandar.com.br/imovel/1/alugar", 200, "https://www.quintoandar.com.br/imovel/1/alugar/casa-3-quartos", "Casa com 3 quartos para alugar", longo, vp.EXISTE),
        ("DF Imóveis", "https://www.dfimoveis.com.br/imovel/x-1", 403, "https://www.dfimoveis.com.br/imovel/x-1", "Just a moment...", "x", vp.BLOQUEADO),
        ("OLX", "https://df.olx.com.br/a-1", None, "", "", "", vp.INDETERMINADO),       # erro de rede
        ("OLX", "https://df.olx.com.br/a-1", 200, "https://df.olx.com.br/a-1", "Casa", "curto", vp.INDETERMINADO),
    ]
    for site, link, status, final, titulo, texto, esperado in casos:
        got = vp.classificar(site, link, status, final, titulo, texto)
        cenario(f"páginas/classificar {site} http={status} título={titulo[:30]!r}: esperado {esperado}", GRAVE if esperado == vp.EXISTE or got == vp.NAO_EXISTE else MEDIO, got == esperado, got)

    with _main_isolado() as main:
        p = PortalFalso("OLX")
        q = PortalFalso("ZAP Imóveis")
        p.lista = [p.anuncio(i) for i in range(1, 6)]
        q.lista = [q.anuncio(i) for i in range(11, 14)]
        _rodar(main, p); _rodar(main, q)
        respostas = {
            "https://falso/casa-1": (200, "https://falso/casa-1", "Casa 1", longo),
            "https://falso/casa-2": (410, "https://falso/casa-2", "Anúncio não encontrado | OLX", "x"),
            "https://falso/casa-3": (403, "https://falso/casa-3", "Attention Required! | Cloudflare", "x"),   # bloqueio: para o OLX
            "https://falso/casa-11": (404, "https://falso/casa-11", "", ""),
            "https://falso/casa-12": (None, "", "", ""),                                                     # erro de rede
            "https://falso/casa-13": (200, "https://falso/casa-13", "Casa 13", longo),
        }
        visitas = []

        def falso(link):
            visitas.append(link)
            return respostas.get(link, (200, link, "Casa", longo))
        t0 = datetime(2026, 11, 12, 12, 0)
        guard_sleep = vp.time.sleep
        vp.time.sleep = lambda s: None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                res = vp.rodada(main.CAMINHO_CSV, limite=50, limite_olx=50, visitar_fn=falso, agora=t0)
            b = {(r["site"], r["id"]): r for r in store.carregar_todos(main.CAMINHO_CSV)}
            cenario("páginas: anúncio com página inexistente (410/404) vira 'anúncio removido'", GRAVE,
                    b[("OLX", "2")]["excluido"] == MOTIVO_REMOVIDO and b[("ZAP Imóveis", "11")]["excluido"] == MOTIVO_REMOVIDO
                    and int(b[("OLX", "2")]["vezes_ausente"]) >= 2, (b[("OLX", "2")]["excluido"], b[("ZAP Imóveis", "11")]["excluido"]))
            cenario("páginas: página que existe continua ativa e fica registrada como verificada", GRAVE,
                    b[("OLX", "1")]["excluido"] == "" and b[("OLX", "1")]["pagina_status"] == "EXISTE" and b[("ZAP Imóveis", "13")]["excluido"] == "", b[("OLX", "1")])
            cenario("páginas: bloqueio anti-robô não remove ninguém e para as visitas àquela fonte", GRAVE,
                    b[("OLX", "3")]["excluido"] == "" and b[("OLX", "4")]["excluido"] == "" and "https://falso/casa-4" not in visitas
                    and b[("OLX", "3")].get("pagina_verificada_em", "") == "", visitas)
            cenario("páginas: erro de rede (indeterminado) não remove e é tentado de novo", GRAVE,
                    b[("ZAP Imóveis", "12")]["excluido"] == "" and b[("ZAP Imóveis", "12")]["pagina_verificada_em"] == "", b[("ZAP Imóveis", "12")])
            visitas.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                vp.rodada(main.CAMINHO_CSV, limite=50, limite_olx=50, visitar_fn=falso, agora=t0 + timedelta(hours=2))
            cenario("páginas: quem foi verificado há menos de 24 h não é revisitado", MEDIO,
                    "https://falso/casa-1" not in visitas and "https://falso/casa-13" not in visitas and "https://falso/casa-12" in visitas, visitas)
            visitas.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                vp.rodada(main.CAMINHO_CSV, limite=50, limite_olx=1, visitar_fn=falso, agora=t0 + timedelta(hours=30))
            cenario("páginas: limite do OLX por rodada é respeitado", MEDIO, sum(1 for v in visitas if re.search(r"casa-[1-5]$", v)) == 1, visitas)
            # a busca do portal ainda lista o anúncio cuja página não existe: não pode voltar
            agora_real = datetime.now().strftime("%Y-%m-%d %H:%M")
            linhas = store.carregar_todos(main.CAMINHO_CSV)
            for r in linhas:
                if r["pagina_status"] == "NAO_EXISTE":
                    r["pagina_verificada_em"] = agora_real
            store.salvar_todos(main.CAMINHO_CSV, linhas)
            b = _rodar(main, p)
            cenario("páginas: anúncio com página inexistente NÃO é restaurado só porque a busca do portal ainda o lista", GRAVE,
                    b["2"]["excluido"] == MOTIVO_REMOVIDO, b["2"]["excluido"])
        finally:
            vp.time.sleep = guard_sleep

    # 8) mesmo id em sites diferentes não se confunde
    with _main_isolado() as main:
        a, b_ = PortalFalso("SiteA"), PortalFalso("SiteB")
        a.lista, b_.lista = [a.anuncio(7)], [b_.anuncio(7, preco=3500)]
        _rodar(main, a)
        base = _rodar(main, b_)
        linhas = store.carregar_todos(main.CAMINHO_CSV)
        cenario("mesmo id em dois sites: duas linhas independentes", GRAVE, len(linhas) == 2 and {r["site"] for r in linhas} == {"SiteA", "SiteB"}, linhas)
        a.lista = []
        for _ in range(2):
            _rodar(main, a)
        linhas = {r["site"]: r for r in store.carregar_todos(main.CAMINHO_CSV)}
        cenario("anúncio some do SiteA: o do SiteB (mesmo id) continua ativo", GRAVE,
                linhas["SiteB"]["excluido"] == "" and linhas["SiteA"]["excluido"] in ("", MOTIVO_REMOVIDO), {s: r["excluido"] for s, r in linhas.items()})


# =====================================================================================
# Camada 3 — base real (somente leitura)
# =====================================================================================

def camada_base(args):
    c = "base"
    from procurador.jobs import aluguel as main
    cfg = _config()
    teto, qmin = cfg["preco_max"], cfg["quartos_min"]
    linhas = store.carregar_todos(str(CSV_ALUGUEL))
    ativos = [r for r in linhas if not r["excluido"]]
    ok(c, len(linhas))

    # exclusão determinística que o filtro de HOJE não confirma = oculto indevidamente
    indevidos = defaultdict(list)
    for r in linhas:
        if r["excluido"] in MOTIVOS_DETERMINISTICOS:
            agora = _motivo(r, "", cfg)
            if not agora:
                no_ar = int(r["vezes_ausente"] or 0) < main.LIMITE_AUSENTE
                indevidos[(r["excluido"], no_ar)].append(f"{_id(r)} | R$ {r['preco_num']} | {r['cidade']} | {r['titulo'][:50]} | {r['link']}")
    for (motivo, no_ar), itens in indevidos.items():
        achado(GRAVE if no_ar else INFO, c, "oculto-indevido",
               f"{len(itens)} anúncio(s) {'AINDA NO AR' if no_ar else 'já fora da busca do portal'} oculto(s) por '{motivo}', "
               f"mas o filtro atual (teto R$ {teto}) deixaria passar", itens)

    # ativo que o filtro de hoje excluiria só pelo título/link/cidade/preço
    devia_sair = [f"{_id(r)} -> {m} | {r['titulo'][:50]}" for r in ativos if (m := _motivo(r, "", cfg))]
    if devia_sair:
        achado(GRAVE, c, "exibido-indevido", f"{len(devia_sair)} anúncio(s) ativo(s) que o filtro atual descartaria", devia_sair)

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    ruins = [f"{_id(r)} quartos={r['quartos']!r}" for r in ativos if not (r["quartos"] or "").isdigit() or int(r["quartos"]) < qmin]
    if ruins:
        achado(MEDIO, c, "quartos", f"{len(ruins)} ativo(s) com menos de {qmin} quartos ou sem o dado", ruins)
    ruins = [f"{_id(r)} preco_num={r['preco_num']!r}" for r in ativos if not num(r["preco_num"]) or num(r["preco_num"]) > teto]
    if ruins:
        achado(GRAVE, c, "preco", f"{len(ruins)} ativo(s) sem preço ou acima do teto R$ {teto}", ruins)

    # aritmética e texto do preço
    ruins = []
    for r in linhas:
        pn = num(r["preco_num"])
        if r["condominio"] != "" and r["preco_aluguel"]:
            if pn is None or int(pn) != int(r["preco_aluguel"]) + int(r["condominio"]):
                ruins.append(f"{_id(r)}: preco_num {r['preco_num']} != {r['preco_aluguel']} + {r['condominio']}")
        if pn and not r["excluido"]:
            digitos = re.sub(r"\D", "", (r["preco"] or "").split(",")[0])
            if digitos and int(digitos) != int(pn):
                ruins.append(f"{_id(r)}: texto {r['preco']!r} != preco_num {r['preco_num']}")
    if ruins:
        achado(GRAVE, c, "preco-incoerente", f"{len(ruins)} linha(s) com preço incoerente", ruins)

    # condomínio suspeito: igual ao aluguel (erro do anunciante) ou muito alto, escondendo o anúncio
    ruins = [f"{_id(r)} aluguel {r['preco_aluguel']} condomínio {r['condominio']} | {r['excluido'] or 'ativo'} | ausente {r['vezes_ausente']}x | {r['link']}"
             for r in linhas if r["condominio"] not in ("", "0") and r["preco_aluguel"] and int(r["condominio"]) == int(r["preco_aluguel"])]
    if ruins:
        achado(GRAVE, c, "condominio-igual-ao-aluguel", f"{len(ruins)} linha(s) com condomínio IGUAL ao aluguel (preço dobrado por erro do anunciante)", ruins)
    ruins = [f"{_id(r)} aluguel {r['preco_aluguel']} condomínio {r['condominio']} | {r['link']}" for r in linhas
             if r["excluido"] == MOTIVO_PRECO and int(r["vezes_ausente"] or 0) < main.LIMITE_AUSENTE and r["preco_aluguel"]
             and r["condominio"] not in ("", "0") and int(r["preco_aluguel"]) <= teto and int(r["condominio"]) >= 0.4 * int(r["preco_aluguel"])]
    if ruins:
        achado(MEDIO, c, "oculto-por-condominio-alto", f"{len(ruins)} anúncio(s) no ar oculto(s) só por um condomínio de 40%+ do aluguel — vale conferir no portal", ruins)

    # condomínio: estado x valor
    ruins = [f"{_id(r)} status={r.get('condominio_status')!r} valor={r['condominio']!r}" for r in linhas
             if (r.get("condominio_status") == "CONFIRMADO") != (r["condominio"] != "") and r.get("condominio_status")]
    if ruins:
        achado(MEDIO, c, "condominio", f"{len(ruins)} linha(s) com estado de condomínio incoerente com o valor", ruins)

    # presença
    ruins = [_id(r) for r in linhas if r["excluido"] == MOTIVO_REMOVIDO and int(r["vezes_ausente"] or 0) < main.LIMITE_AUSENTE]
    if ruins:
        achado(GRAVE, c, "presenca", f"{len(ruins)} 'anúncio removido' com menos de {main.LIMITE_AUSENTE} ausências contadas", ruins)
    ruins = [f"{_id(r)} ausente {r['vezes_ausente']}x" for r in ativos if int(r["vezes_ausente"] or 0) >= main.LIMITE_AUSENTE]
    if ruins:
        achado(MEDIO, c, "presenca", f"{len(ruins)} ativo(s) com {main.LIMITE_AUSENTE}+ ausências (deveriam estar como removidos)", ruins)

    # chaves, campos obrigatórios
    rep = [k for k, n in Counter(_id(r) for r in linhas).items() if n > 1]
    if rep:
        achado(GRAVE, c, "duplicata", f"{len(rep)} (site,id) repetido(s) no CSV", rep)
    ruins = [f"{_id(r)} sem {campo}" for r in ativos for campo in ("titulo", "link", "preco", "site", "id") if not r.get(campo)]
    if ruins:
        achado(GRAVE, c, "campos", f"{len(ruins)} ativo(s) com campo obrigatório vazio", ruins)
    ruins = [f"{_id(r)} {r['titulo'][:40]!r}" for r in ativos if r["titulo"].startswith(("?", "http")) or len(r["titulo"].strip()) < 4]
    if ruins:
        achado(MEDIO, c, "titulo", f"{len(ruins)} ativo(s) com título corrompido", ruins)
    ruins = [f"{_id(r)} {r['link'][:80]}" for r in ativos if not r["link"].startswith("http") or "?" in r["link"]]
    if ruins:
        achado(MEDIO, c, "link", f"{len(ruins)} ativo(s) com link estranho (sem http ou com query)", ruins)

    # cidade: a recalculada pelo texto diverge da gravada e muda a elegibilidade?
    muda = []
    for r in linhas:
        recalc = cidades.extrair(r["site"], r["localizacao"])
        if recalc != r["cidade"] and ((recalc in filtros.CIDADES_EXCLUIDAS) != (r["cidade"] in filtros.CIDADES_EXCLUIDAS)):
            muda.append(f"{_id(r)} gravada={r['cidade']!r} recalculada={recalc!r} loc={r['localizacao'][:50]!r} excluido={r['excluido']!r}")
    if muda:
        achado(MEDIO, c, "cidade", f"{len(muda)} linha(s) em que recalcular a cidade pelo texto mudaria a regra de cidade excluída "
               "(pode ser correção vinda da página do anúncio — revisar)", muda)
    sem_mapa = Counter(r["cidade"] for r in ativos if not cidades.centroide(r["cidade"]))
    if sem_mapa:
        achado(MEDIO, c, "mapa", f"{sum(sem_mapa.values())} ativo(s) em cidade sem coordenada (fora do mapa)", [f"{k!r}: {v}" for k, v in sem_mapa.most_common()])
    genericos = [f"{_id(r)} {r['localizacao'][:60]}" for r in ativos if r["cidade"] in ("Brasília", "Distrito Federal", "")]
    if genericos:
        achado(INFO, c, "cidade-generica", f"{len(genericos)} ativo(s) com cidade genérica (não aparecem ao filtrar por uma RA específica)", genericos)

    # pendência de descrição: ativo exibido sem ter passado pelos filtros de texto
    pend = [r for r in ativos if r["detalhe_ok"] != "1"]
    velhos = [f"{_id(r)} desde {r['encontrado_em']}" for r in pend
              if r["encontrado_em"] and r["encontrado_em"] < (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M")]
    if velhos:
        achado(MEDIO, c, "pendente", f"{len(velhos)} ativo(s) há mais de 2 dias sem a descrição checada (filtros de pet/parte não aplicados)", velhos)

    # possível duplicata entre sites (mesmo imóvel): só informativo — nenhum é ocultado
    grupos = defaultdict(list)
    for r in ativos:
        b = cidades.bairro(r["site"], r["localizacao"])
        if b and r["area_m2"]:
            grupos[(r["cidade"], b, r.get("preco_aluguel") or r["preco_num"], r["quartos"], r["area_m2"])].append(_id(r))
    dup = [f"{k}: {v}" for k, v in grupos.items() if len({x.split(':')[0] for x in v}) > 1]
    if dup:
        achado(INFO, c, "possivel-duplicata", f"{len(dup)} grupo(s) de possível mesmo imóvel em sites diferentes (todos exibidos, com selo)", dup)

    # QuintoAndar: id marcado como "já visto" sem estar no CSV só pode ser não-casa
    vistos_arq = DIR / "quintoandar_ids_vistos.txt"
    if vistos_arq.exists():
        ok(c)
        vistos = {x.strip() for x in vistos_arq.read_text().split() if x.strip()}
        no_csv = {r["id"] for r in linhas if r["site"] == "QuintoAndar"}
        achado(INFO, c, "quintoandar-vistos", f"QuintoAndar: {len(vistos)} ids marcados como já vistos, {len(vistos & no_csv)} deles no CSV; "
               f"{len(vistos - no_csv)} foram rejeitados na entrada e nunca mais são reavaliados (devem ser só não-casas — a camada 'rede' confere)")

    resumo = Counter(r["excluido"] or "ATIVO" for r in linhas)
    achado(INFO, c, "resumo", f"{len(linhas)} linhas: " + ", ".join(f"{k}={v}" for k, v in resumo.most_common()))


# =====================================================================================
# Camada 4 — página (Chromium real)
# =====================================================================================

def camada_pagina(args):
    c = "pagina"
    try:
        from playwright.sync_api import sync_playwright
        from procurador.web import gerar_pagina
        from tests.testes_interface import servir
    except Exception as e:  # noqa: BLE001
        achado(MEDIO, c, "ambiente", f"não consegui carregar o Playwright/gerador: {e}")
        return
    linhas = store.carregar_todos(str(CSV_ALUGUEL))
    elegiveis = {_id(r): r for r in linhas if not r["excluido"]}

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        html = os.path.join(tmp, "anuncios.html")
        with contextlib.redirect_stdout(io.StringIO()):
            gerar_pagina.gerar(caminho_csv=str(CSV_ALUGUEL), caminho_html=html)
        browser = p.chromium.launch()
        try:
            with servir(tmp) as base:
                pg = browser.new_context(viewport={"width": 1300, "height": 900}).new_page()
                erros = []
                pg.on("pageerror", lambda e: erros.append(str(e)))
                pg.goto(base + "/anuncios.html", wait_until="load", timeout=60000)
                if elegiveis:
                    pg.wait_for_selector(".card", timeout=30000)
                dados = {d["i"]: d for d in pg.evaluate("JSON.parse(document.getElementById('dados').textContent)")}

                def todos_os_cards():
                    for _ in range(600):
                        if pg.evaluate("(() => { var b = document.getElementById('mais'); if (b.hidden) return true; b.click(); return false; })()"):
                            break
                        pg.wait_for_timeout(15)
                    return pg.evaluate("""() => Array.from(document.querySelectorAll('#grid .card')).filter(c => !c.hidden && c.offsetParent !== null).map(c => ({
                        id: c.dataset.id, preco: (c.querySelector('.preco')||{}).innerText || '', titulo: (c.querySelector('h2')||{}).innerText || '',
                        link: (c.querySelector('a.card-body')||{}).href || '', local: (c.querySelector('.local')||{}).innerText || '',
                        img: (c.querySelector('img')||{}).src || '' }))""")

                cards = todos_os_cards()
                ids = [x["id"] for x in cards]
                ok(c, len(elegiveis) + 5)
                # o mesmo imóvel em vários portais vira um card só: quem está em "o" de um card
                # visível está na página (com link próprio), só não tem card separado
                rep = {o["i"]: d["i"] for d in dados.values() for o in d.get("o", [])}
                agrupados = {m for m, p in rep.items() if p in ids}
                faltam, sobram = set(elegiveis) - set(ids) - agrupados, set(ids) - set(elegiveis)
                links_ruins = [f"{o['i']}: link {o['k'][:60]!r} != CSV" for d in dados.values() for o in d.get("o", [])
                               if o["i"] in elegiveis and o["k"].rstrip("/") != elegiveis[o["i"]]["link"].rstrip("/")]
                if links_ruins:
                    achado(GRAVE, c, "agrupado-link", "anúncio agrupado com link diferente do CSV", links_ruins)
                if set(rep) - set(elegiveis):
                    achado(GRAVE, c, "agrupado-indevido", "anúncio agrupado num card sem linha elegível no CSV", sorted(set(rep) - set(elegiveis)))
                if faltam:
                    achado(GRAVE, c, "card-ausente", f"{len(faltam)} elegível(is) do CSV SEM card visível na página (filtros padrão, navegador limpo)", sorted(faltam))
                if sobram:
                    achado(GRAVE, c, "card-indevido", f"{len(sobram)} card(s) na página sem linha elegível no CSV", sorted(sobram))
                if len(ids) != len(set(ids)):
                    achado(GRAVE, c, "card-repetido", "há cards repetidos na página", [k for k, n in Counter(ids).items() if n > 1])
                if erros:
                    achado(GRAVE, c, "javascript", "erro de JavaScript ao carregar a página", erros)

                # conteúdo de cada card = linha do CSV
                diverg = []
                for x in cards:
                    r = elegiveis.get(x["id"])
                    if not r:
                        continue
                    ok(c)
                    preco_card = re.sub(r"\s*[*ⓘ]\s*$", "", x["preco"]).strip()
                    if preco_card != r["preco"].strip():
                        diverg.append(f"{x['id']}: preço no card {x['preco']!r} != CSV {r['preco']!r}")
                    if x["titulo"].strip() != " ".join(r["titulo"].split()):
                        diverg.append(f"{x['id']}: título no card {x['titulo'][:40]!r} != CSV {r['titulo'][:40]!r}")
                    if x["link"].rstrip("/") != r["link"].rstrip("/"):
                        diverg.append(f"{x['id']}: link do card {x['link'][:70]!r} != CSV {r['link'][:70]!r}")
                    pendente = not condominio.custo_total_confirmado(r)
                    if x["preco"].rstrip().endswith("*") != pendente:
                        diverg.append(f"{x['id']}: asterisco de custo pendente {'faltando' if pendente else 'sobrando'}")
                    if not x["img"]:
                        diverg.append(f"{x['id']}: card sem imagem (nem a substituta)")
                if diverg:
                    achado(GRAVE, c, "card-divergente", f"{len(diverg)} divergência(s) entre card e CSV", diverg)

                contador = pg.locator("#f-contador").inner_text()
                m = re.match(r"(\d+) de (\d+)", contador)
                if not m or int(m.group(1)) != len(ids) or int(m.group(2)) != len(elegiveis) - len(agrupados):
                    achado(GRAVE, c, "contador", f"contador {contador!r} não bate com {len(ids)} cards / {len(elegiveis)} elegíveis")

                # cada filtro de seleção particiona os anúncios sem perder ninguém
                def particao(seletor, nome, ignorar=("",)):
                    valores = [v for v in pg.locator(f"{seletor} option").evaluate_all("els => els.map(e => e.value)") if v not in ignorar]
                    vistos_ = Counter()
                    for v in valores:
                        pg.select_option(seletor, v)
                        for x in todos_os_cards():
                            vistos_[x["id"]] += 1
                    pg.select_option(seletor, "")
                    ok(c, len(valores))
                    perdidos = {k for k in elegiveis if rep.get(k, k) not in vistos_}
                    # card de grupo aparece no filtro de cada portal em que o imóvel está: é o esperado
                    repetidos = [k for k, n in vistos_.items() if n > 1 and not (nome == "site" and dados[k].get("o"))]
                    if perdidos:
                        achado(GRAVE, c, f"filtro-{nome}", f"{len(perdidos)} anúncio(s) não aparecem em NENHUMA opção do filtro de {nome}",
                               [f"{k} ({nome}={dados[rep.get(k, k)].get('c' if nome == 'cidade' else 's')!r})" for k in sorted(perdidos)])
                    if repetidos:
                        achado(MEDIO, c, f"filtro-{nome}", f"{len(repetidos)} anúncio(s) aparecem em mais de uma opção do filtro de {nome}", repetidos)

                particao("#f-cidade", "cidade")
                particao("#f-site", "site")
                if pg.locator("#f-custo").count():
                    particao("#f-custo", "custo")

                # filtros numéricos nos limites: nada some indevidamente
                n_cards = len(elegiveis) - len(agrupados)  # um card por imóvel (agrupados não têm card próprio)
                pg.fill("#f-preco", str(_config()["preco_max"]))
                n = len(todos_os_cards())
                ok(c)
                if n != n_cards:
                    achado(GRAVE, c, "filtro-preco", f"filtro de preço no próprio teto mostra {n} de {len(elegiveis)}")
                pg.fill("#f-preco", "")
                pg.select_option("#f-quartos", str(_config()["quartos_min"]))
                n = len(todos_os_cards())
                ok(c)
                if n != n_cards:
                    achado(GRAVE, c, "filtro-quartos", f"filtro de quartos no mínimo configurado mostra {n} de {len(elegiveis)}")
                pg.select_option("#f-quartos", "0")
                # busca por texto acha o anúncio pelo título e pelo bairro
                amostra = random.Random(7).sample(sorted(elegiveis), min(25, len(elegiveis)))
                nao_achou = []
                for k in amostra:
                    termo = elegiveis[k]["titulo"].strip()[:25]
                    if len(termo) < 4:
                        continue
                    pg.fill("#f-busca", termo)
                    ok(c)
                    if rep.get(k, k) not in {x["id"] for x in todos_os_cards()}:
                        nao_achou.append(f"{k} buscando {termo!r}")
                pg.fill("#f-busca", "")
                if nao_achou:
                    achado(GRAVE, c, "busca", f"{len(nao_achou)} anúncio(s) não são encontrados pela busca do próprio título", nao_achou)

                # ordenações não perdem ninguém
                for ordem in pg.locator("#f-ordem option").evaluate_all("els => els.map(e => e.value)"):
                    pg.select_option("#f-ordem", ordem)
                    ok(c)
                    if len(todos_os_cards()) != n_cards:
                        achado(GRAVE, c, "ordem", f"ordenação {ordem!r} muda a quantidade de cards")
                pg.locator("#f-limpar").click()

                # mapa: um marcador por anúncio com coordenada
                if pg.evaluate("!!window.L"):
                    pg.evaluate("""() => { var o = L.map; L.map = function (a, b) { var m = o.call(L, a, b); window.__map = m; return m; }; }""")
                    pg.locator("#f-mapa").click()
                    pg.wait_for_timeout(700)
                    marc = pg.evaluate("""() => { var n = 0; window.__map.eachLayer(function (l) { if (l.getLatLng && l.options && l.options.fillColor) n++; }); return n; }""")
                    com_coord = sum(1 for k in elegiveis if k in dados and dados[k].get("la") is not None)
                    ok(c)
                    if marc != com_coord:
                        achado(GRAVE, c, "mapa", f"mapa com {marc} marcador(es), esperado {com_coord}")
                else:
                    achado(INFO, c, "mapa", "Leaflet não carregou (sem rede): mapa não conferido")
                if erros:
                    achado(GRAVE, c, "javascript", "erro de JavaScript durante a interação", erros)
        finally:
            browser.close()

    # página servida x CSV de agora (defasagem = página desatualizada)
    try:
        from procurador.qualidade import auditar
        no_ar = auditar.ids_no_html(str(DIR / "anuncios.html"))
        ok(c)
        if no_ar is not None and no_ar != set(elegiveis):
            achado(MEDIO, c, "pagina-servida", f"a página servida (anuncios.html) difere do CSV: {len(set(elegiveis) - no_ar)} elegível(is) fora dela, "
                   f"{len(no_ar - set(elegiveis))} card(s) a mais — normal só se uma busca estiver gravando agora",
                   sorted(set(elegiveis) - no_ar)[:10] + sorted(no_ar - set(elegiveis))[:10])
    except Exception as e:  # noqa: BLE001
        achado(INFO, c, "pagina-servida", f"não comparei com a página servida: {e}")


# =====================================================================================
# Camada 5 — rede (portais reais; só com --rede)
# =====================================================================================

def _cache_descricoes():
    CACHE.mkdir(exist_ok=True)
    arq = CACHE / "descricoes.json"
    return arq, (json.loads(arq.read_text()) if arq.exists() else {})


def _trecho_que_disparou(titulo, descricao):
    """Devolve o pedaço do texto (normalizado) que acionou a regra de parte/pet, com contexto."""
    texto = filtros._normalizar(f"{titulo} {descricao}")
    for termo in filtros.TERMOS_PARTE_DO_IMOVEL:
        i = texto.find(termo)
        if i >= 0:
            return f"[termo '{termo}'] …{texto[max(0, i - 70):i + len(termo) + 70]}…".replace("\n", " ")
    for p in filtros.PADROES_ANDAR_OU_PARTE + filtros.PADROES_NAO_ACEITA_ANIMAIS:
        if (m := p.search(texto)):
            return f"[regex] …{texto[max(0, m.start() - 70):m.end() + 70]}…".replace("\n", " ")
    return ""


def _q(a):
    try:
        return int(a.get("quartos") or 0)
    except (TypeError, ValueError):
        return 0


def _externos_dfimoveis(teto):
    from procurador.portais import dfimoveis_scraper as df
    todos = {}
    for pag in range(1, 200):
        html = df._pegar_com_retentativa(df.build_url(pag, modo="aluguel", tipo_imovel="casa", preco_max=int(teto * 1.25)))
        cards = df._parse_pagina(html)
        novos = [x for x in cards if x["id"] not in todos]
        if not novos:
            break
        todos.update({x["id"]: x for x in novos})
        time.sleep(1)
    return list(todos.values()), None


def _externos_chaves(teto):
    from procurador.portais import chavesnamao_scraper as cn
    itens = []
    for pag in range(1, 60):
        lista = cn._extrair_lista(cn._pegar(cn.build_url(pag)))
        if not lista:
            break
        itens += [a for a in map(cn._montar_anuncio, lista) if a]
        time.sleep(1)
    return itens, None


def _externos_invicta(teto):
    from procurador.portais import invicta_scraper as inv
    itens, total = [], None
    for pag in range(1, 20):
        html = inv._pegar(inv.build_url(pag, "aluguel", "casa"))
        total = inv._total_do_site(html) if total is None else total
        cards = inv._parse_pagina(html)
        if not cards:
            break
        itens += cards
        time.sleep(1)
    return itens, total


def _externos_cloudflare(modulo, teto):
    """ZAP / WImóveis sem o filtro de quartos na URL e com teto folgado."""
    todos, total = {}, None
    with modulo.abrir_navegador() as nav:
        for pag in range(1, 60):
            cards, texto = modulo._ler_pagina(nav, modulo.build_url(pag, modo="aluguel", tipo_imovel="casa", preco_max=int(teto * 1.05), quartos_min=0))
            if cards is None:
                return list(todos.values()), total, "bloqueio/erro na página %d" % pag
            if total is None:
                m = modulo._PADRAO_TOTAL.search(texto or "")
                total = int(m.group(1).replace(".", "")) if m else None
            novos = [a for a in map(modulo._montar_anuncio, cards) if a and a["id"] not in todos]
            if not cards or not novos:
                break
            todos.update({a["id"]: a for a in novos})
            time.sleep(1.5)
    return list(todos.values()), total, None


def _externos_olx(teto, max_paginas):
    from procurador.portais import olx_scraper as olx
    vistos, todos, total, aviso = set(), [], None, None
    with olx.abrir_navegador() as pg:
        for pagina in range(1, max_paginas + 1):
            try:
                pg.goto(f"{olx.BASE_URL.format(modo='aluguel')}?pe={int(teto * 1.25)}&o={pagina}&sf=1", timeout=25000)
            except Exception as e:  # noqa: BLE001
                aviso = f"parou na página {pagina}: {type(e).__name__}"
                break
            pg.wait_for_timeout(3500)
            if pagina == 1:
                m = re.search(r"([\d.]+)\s+resultados", pg.inner_text("body")[:4000])
                total = int(m.group(1).replace(".", "")) if m else None
            novos = [a for a in olx._parse_pagina(pg.content()) if a["id"] not in vistos]
            if not novos:
                if pagina == 1:
                    aviso = "página 1 vazia (bloqueio?)"
                break
            vistos.update(a["id"] for a in novos)
            todos += novos
            time.sleep(3)
    return todos, total, aviso


def camada_rede(args):
    c = "rede"
    from procurador.jobs import aluguel as main
    cfg = _config()
    teto, qmin = cfg["preco_max"], cfg["quartos_min"]
    linhas = store.carregar_todos(str(CSV_ALUGUEL))
    por_chave = {(r["site"], r["id"]): r for r in linhas}
    no_ar_por_site: dict[str, dict] = {}

    fontes = {
        "DF Imóveis": lambda: _externos_dfimoveis(teto) + (None,),
        "Chaves na Mão": lambda: _externos_chaves(teto) + (None,),
        "Invicta Imóveis": lambda: _externos_invicta(teto) + (None,),
        "WImóveis": lambda: _externos_cloudflare(importlib.import_module("procurador.portais.wimoveis_scraper"), teto),
        "ZAP Imóveis": lambda: _externos_cloudflare(importlib.import_module("procurador.portais.zap_scraper"), teto),
        "OLX": lambda: _externos_olx(teto, args.paginas_olx),
    }
    for site, coletar in fontes.items():
        if args.fontes and not any(site.lower().startswith(f.lower()) for f in args.fontes):
            continue
        try:
            externos, total, aviso = coletar()
        except Exception as e:  # noqa: BLE001
            achado(MEDIO, c, "portal-inacessivel", f"{site}: contraprova não rodou ({type(e).__name__}: {str(e)[:120]})")
            continue
        ok(c, len(externos))
        no_ar_por_site[site] = {a["id"]: a for a in externos}
        elegiveis = [a for a in externos if a.get("preco_num") and a["preco_num"] <= teto and _q(a) >= qmin]
        info = f"{site}: {len(externos)} lidos" + (f" de {total} declarados" if total else "") + f", {len(elegiveis)} com {qmin}+ quartos até R$ {teto}"
        if aviso:
            achado(MEDIO, c, "contraprova-parcial", f"{info} — leitura PARCIAL ({aviso}); ausências abaixo valem só para o que foi lido")
        elif total and len(externos) < 0.9 * total and site != "ZAP Imóveis":
            achado(MEDIO, c, "contraprova-parcial", f"{info} — li menos de 90% do que o portal declara")
        ausentes, removidos, precos, descartes = [], [], [], Counter()
        for a in elegiveis:
            r = por_chave.get((site, a["id"]))
            if not r:
                ausentes.append(f"{site}:{a['id']} | R$ {a['preco_num']} | {a.get('quartos')}q | {a.get('localizacao', '')[:40]} | {a['link']}")
                continue
            if r["excluido"] == MOTIVO_REMOVIDO:
                removidos.append(f"{_id(r)} | ausente {r['vezes_ausente']}x | {r['link']}")
            elif r["excluido"]:
                descartes[r["excluido"]] += 1
            aluguel_base = int(float(r.get("preco_aluguel") or r["preco_num"] or 0))
            if aluguel_base and a["preco_num"] != aluguel_base and r["excluido"] in ("", MOTIVO_PRECO):
                precos.append(f"{_id(r)} portal R$ {a['preco_num']} x base R$ {aluguel_base} (total exibido {r['preco_num']}) | {r['excluido'] or 'ativo'}")
        achado(INFO, c, "contraprova", f"{info}; na base: {len(elegiveis) - len(ausentes)}; descartes: {dict(descartes) or 'nenhum'}")
        if ausentes:
            # anúncio recém-publicado (ainda não houve busca) não é perda: o próximo scan pega
            achado(GRAVE if len(ausentes) > max(3, 0.05 * len(elegiveis)) else MEDIO, c, "ausente-da-base",
                   f"{site}: {len(ausentes)} anúncio(s) elegível(is) NO AR que não estão na base (se forem recém-publicados, o próximo scan pega)", ausentes)
        if removidos:
            achado(GRAVE, c, "removido-mas-no-ar", f"{site}: {len(removidos)} anúncio(s) NO AR marcados como 'anúncio removido' na base", removidos)
        if precos:
            achado(GRAVE, c, "preco-defasado", f"{site}: {len(precos)} anúncio(s) com aluguel diferente no portal e na base", precos)

    # quem está ativo na base e não está mais no portal (só onde a leitura foi completa) é
    # tratado pelo pipeline em 2 buscas — aqui só informa
    for site, externos in no_ar_por_site.items():
        fantasmas = [_id(r) for r in linhas if r["site"] == site and not r["excluido"] and r["id"] not in externos]
        if fantasmas:
            achado(INFO, c, "ativo-fora-do-portal", f"{site}: {len(fantasmas)} ativo(s) na base que a contraprova não viu no portal "
                   "(some sozinho após 2 buscas completas; pode ser limite de leitura)", fantasmas)

    # ---------- releitura das descrições de quem foi oculto por TEXTO e ainda está no ar
    arq, cache = _cache_descricoes()
    validade = (datetime.now() - timedelta(days=3)).isoformat()
    modulos = {m.SITE: m for m in map(importlib.import_module, ("procurador.portais.dfimoveis_scraper", "procurador.portais.invicta_scraper", "procurador.portais.zap_scraper", "procurador.portais.wimoveis_scraper", "procurador.portais.chavesnamao_scraper"))}
    alvo = [r for r in linhas if r["excluido"] in MOTIVOS_DE_TEXTO and int(r["vezes_ausente"] or 0) < main.LIMITE_AUSENTE
            and (not args.fontes or any(r["site"].lower().startswith(f.lower()) for f in args.fontes))]
    alvo.sort(key=lambda r: r["site"] == "OLX")  # OLX por último: o navegador dele fica aberto e
    # o Playwright síncrono não deixa abrir outro (ZAP/WImóveis) enquanto isso
    restaurar, confirmados, sem_leitura = [], [], Counter()
    olx_lidos, olx_bloqueado, pg_olx, ctx_olx = 0, False, None, None

    def descricao_de(r):
        nonlocal olx_lidos, olx_bloqueado, pg_olx, ctx_olx
        k = _id(r)
        if k in cache and cache[k]["quando"] > validade:
            return cache[k]["descricao"]
        if r["site"] == "OLX":
            from procurador.portais import olx_scraper
            if olx_bloqueado or olx_lidos >= args.limite_olx:
                return None
            if pg_olx is None:
                ctx_olx = olx_scraper.abrir_navegador()
                pg_olx = ctx_olx.__enter__()
            det = olx_scraper.buscar_detalhe(pg_olx, r["link"])
            olx_lidos += 1
            time.sleep(args.pausa_olx)
            if det["bloqueado"]:
                olx_bloqueado = True
                return None
        elif r["site"] in modulos:
            det = modulos[r["site"]].buscar_detalhe(r["link"])
            time.sleep(0.4)
            if det.get("bloqueado"):
                return None
        else:
            return None
        if not det.get("descricao") and not det.get("fotos"):
            return None
        cache[k] = {"descricao": det["descricao"], "quando": datetime.now().isoformat()}
        arq.write_text(json.dumps(cache, ensure_ascii=False))
        return det["descricao"]

    try:
        for r in alvo:
            try:
                desc = descricao_de(r)
            except Exception as e:  # noqa: BLE001
                sem_leitura[f"{r['site']} ({type(e).__name__})"] += 1
                continue
            if desc is None:
                sem_leitura[r["site"]] += 1
                continue
            ok(c)
            agora = _motivo(r, desc, cfg)
            if not agora:
                restaurar.append(f"{_id(r)} | oculto por '{r['excluido']}' | {r['titulo'][:45]} | {r['link']}")
            else:
                confirmados.append(f"{_id(r)} | {agora} | {_trecho_que_disparou(r['titulo'], desc)}")
    finally:
        if ctx_olx is not None:
            ctx_olx.__exit__(None, None, None)
    if restaurar:
        achado(GRAVE, c, "oculto-por-texto-indevido", f"{len(restaurar)} anúncio(s) NO AR oculto(s) por texto que o filtro ATUAL deixaria passar "
               "(regra antiga já corrigida ou descrição mudou)", restaurar)
    if sem_leitura:
        achado(MEDIO, c, "nao-relido", f"{sum(sem_leitura.values())} oculto(s) por texto não puderam ser relidos: {dict(sem_leitura)}"
               + (" — OLX bloqueou" if olx_bloqueado else ""))
    if confirmados:
        (CACHE / "revisao_ocultos_por_texto.txt").write_text("\n".join(confirmados), encoding="utf-8")
        achado(INFO, c, "revisao-humana", f"{len(confirmados)} oculto(s) por texto confirmados pelo filtro atual — trecho que disparou cada um em "
               f"{CACHE / 'revisao_ocultos_por_texto.txt'} (vale passar o olho: é onde um falso positivo novo aparece)", confirmados)


# =====================================================================================

CAMADAS = {"filtros": camada_filtros, "pipeline": camada_pipeline, "base": camada_base, "pagina": camada_pagina, "rede": camada_rede}


def relatorio():
    ordem = {GRAVE: 0, MEDIO: 1, INFO: 2}
    ACHADOS.sort(key=lambda a: (ordem[a["gravidade"]], a["camada"]))
    linhas = [f"# Relatório do harness — {datetime.now():%Y-%m-%d %H:%M}", "",
              "Verificações executadas: " + ", ".join(f"{k}={v}" for k, v in CONTAGEM.items()), ""]
    for a in ACHADOS:
        linhas.append(f"## [{a['gravidade']}] {a['camada']}/{a['codigo']}")
        linhas.append(a["mensagem"])
        linhas += [f"- {e}" for e in a["exemplos"]]
        linhas.append("")
    (DIR / "relatorio_harness.md").write_text("\n".join(linhas), encoding="utf-8")
    (DIR / "relatorio_harness.json").write_text(json.dumps({"quando": datetime.now().isoformat(), "verificacoes": CONTAGEM, "achados": ACHADOS}, ensure_ascii=False, indent=1), encoding="utf-8")
    for a in ACHADOS:
        print(f"[{a['gravidade']}] {a['camada']}/{a['codigo']}: {a['mensagem']}")
        for e in a["exemplos"][:6]:
            print(f"        - {e[:230]}")
        if len(a["exemplos"]) > 6:
            print(f"        … +{len(a['exemplos']) - 6} (ver relatorio_harness.md)")
    n = Counter(a["gravidade"] for a in ACHADOS)
    print(f"\nVerificações: {sum(CONTAGEM.values())} ({dict(CONTAGEM)})")
    print(f"Resultado: {n[GRAVE]} grave(s), {n[MEDIO]} médio(s), {n[INFO]} informativo(s) — relatório em relatorio_harness.md")
    return 1 if n[GRAVE] else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rede", action="store_true", help="inclui a camada que acessa os portais")
    ap.add_argument("--so", default="", help="camadas separadas por vírgula (filtros,pipeline,base,pagina,rede)")
    ap.add_argument("--fontes", nargs="*", default=[], help="na camada rede, só estes portais (prefixo do nome)")
    ap.add_argument("--limite-olx", type=int, default=12, help="máx. de páginas de anúncio do OLX relidas por execução")
    ap.add_argument("--pausa-olx", type=float, default=10, help="segundos entre páginas de anúncio do OLX")
    ap.add_argument("--paginas-olx", type=int, default=12, help="máx. de páginas da listagem do OLX na contraprova")
    args = ap.parse_args()
    escolhidas = [x for x in args.so.split(",") if x] or [k for k in CAMADAS if k != "rede" or args.rede]
    for nome in escolhidas:
        print(f"== camada {nome}…", flush=True)
        try:
            CAMADAS[nome](args)
        except Exception as e:  # noqa: BLE001 — erro do harness vira achado, não aborta as outras camadas
            import traceback
            achado(GRAVE, nome, "harness", f"a camada quebrou: {type(e).__name__}: {e}", traceback.format_exc().splitlines()[-6:])
    return relatorio()


if __name__ == "__main__":
    sys.exit(main())

"""Filtros pra descartar anúncios que não interessam."""
import re
import unicodedata


def _normalizar(texto: str) -> str:
    texto = texto.lower()
    texto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in texto if not unicodedata.combining(c))


# o título de anúncio de imóvel convencionalmente começa com o tipo dele
# ("Casa...", "Apartamento...") — olha só o INÍCIO do título (não a descrição
# inteira, nem o meio do título) pra não confundir com uma casa que só cita
# "apartamento" em algum outro contexto (prédio vizinho, ex-morador, etc.).
# Visto na prática: a busca de "casas" do OLX às vezes traz apartamento junto.
PADRAO_NAO_E_CASA_TITULO = re.compile(r"^\s*(apartamento|apto\.?|kitnet|kit\.?net|quitinete|studio|estudio)\b")

# o link também costuma ter o tipo do imóvel no próprio endereço (o ZAP, por
# exemplo: ".../aluguel-apartamento-3-quartos-.../"). Serve de reforço pros
# casos em que o título que a gente monta não é a frase descritiva do site
# (vira só "Bairro, Cidade", sem indicar o tipo) — visto na prática com o
# ZAP. Diferente do título, aqui não precisa ancorar no início: é uma URL
# gerada pelo site a partir do próprio anúncio, não texto livre onde bater
# no meio poderia ser sobre outra coisa.
PADRAO_NAO_E_CASA_LINK = re.compile(r"[-/](apartamento|apto|kitnet|kit-net|quitinete|studio)[-/]")

# Título de chamada comercial (“Compre sua casa parcelada”, “Saia do aluguel”,
# “Realize o sonho da casa própria”): anúncio-molde de intermediário de
# financiamento/consórcio, não descreve um imóvel específico — o mesmo texto é
# repostado várias vezes com preços diferentes. Só olha o INÍCIO do título e
# exige a frase de chamada (não basta "parcelado"/"financiamento" no título:
# “Vendo casa no P Sul (parcelado)” é imóvel de verdade).
PADROES_TITULO_PROPAGANDA = [
    re.compile(r"^\W*(compre|adquira|conquiste|garanta)\s+(ja\s+)?(a\s+|o\s+)?(sua|seu)\s+(casa|imovel|lar|propria)"),
    re.compile(r"^\W*(saia|sair)\s+do\s+aluguel"),
    re.compile(r"^\W*(pare\s+de\s+pagar|chega\s+de)\s+(pagar\s+)?(aluguel|sonhar)"),
    re.compile(r"^\W*(realize|realizando|conquiste)\s+(o\s+)?(seu\s+)?sonho\s+d[aeo]\s+(a\s+)?casa\s+propria"),
]
MOTIVO_PROPAGANDA = "anúncio de propaganda (não descreve um imóvel)"


def titulo_e_propaganda(titulo: str) -> bool:
    t = _normalizar(titulo)
    return any(p.search(t) for p in PADROES_TITULO_PROPAGANDA)


TERMOS_PARTE_DO_IMOVEL = [
    # divide o imóvel em andares/partes — frases contextuais o bastante pra não
    # bater em descrição de sobrado inteiro (ex: "suíte no pavimento superior").
    # "parte superior"/"parte inferior" SOZINHOS não entram aqui de propósito:
    # bateram em "cozinha integrada na parte superior" de uma casa completa de
    # 2 andares (falso positivo real) — viraram PADROES_ANDAR_OU_PARTE abaixo,
    # que exige um contexto que realmente indique aluguel parcial.
    "apenas do terreo", "apenas o terreo", "somente o terreo", "somente do terreo",
    "sem acesso a",
    # mais de uma casa no mesmo lote (mesmo quando cada uma tem entrada própria)
    "compartilha o lote", "compartilhamento de lote", "dividem o lote",
    "mesmo lote", "no mesmo lote", "casa de fundo", "casa nos fundos",
    "casa dos fundos", "fundos do lote", "duas casas no lote", "2 casas no lote",
    "mais de uma casa no lote", "divide o lote", "divide lote", "lote compartilhado",
    # "Obs: Não é sozinha no lote" (OLX 1549978022) — "é sozinha no lote" NÃO casa
    "nao e sozinha no lote", "nao e sozinho no lote", "nao e unica no lote",
    "nao e a unica casa", "nao fica sozinha no lote", "nao e sozinha no terreno",
    # mesma ideia com "terreno" (WImóveis 3033765165: "no terreno há duas casas independentes")
    "duas casas no terreno", "2 casas no terreno", "no mesmo terreno", "terreno ha duas casas",
    "terreno ha 2 casas", "duas casas independentes", "2 casas independentes",
]

# "parte/andar/piso/pavimento superior/inferior/térreo": só conta como aluguel
# parcial quando o texto enquadra O IMÓVEL OFERECIDO como sendo aquela parte —
# não quando é só descrição de layout de uma casa completa (“sala no andar
# superior”, “suítes no pavimento superior e 1 no térreo” são casas inteiras).
NIVEL = r"(superior|inferior|terre[oa]|de cima|de baixo)"
PARTE_OU_ANDAR = r"(parte|andar|piso|pavimento)"
PADROES_ANDAR_OU_PARTE = [
    # "(parte superior)" entre parênteses — anotação direta do que está sendo ofertado
    re.compile(r"\(\s*" + PARTE_OU_ANDAR + r"\s+" + NIVEL + r"\s*\)"),
    # "parte superior sobrado/casa/imóvel..." — a descrição chama a própria
    # unidade de "parte superior", geralmente como primeira linha do anúncio
    re.compile(PARTE_OU_ANDAR + r"\s+" + NIVEL + r"\s+(sobrado|casa|imovel|apartamento|kitnet)"),
    # "localizado/situado na/no andar superior" etc.
    # o sujeito tem que ser o imóvel ("imóvel localizado no andar superior"):
    # "área gourmet localizada na parte superior da casa" é casa inteira
    # (falso positivo real, DF Imóveis 1449732)
    re.compile(r"\b(imovel|apartamento|unidade|casa|sobrado)\s+(esta\s+)?(localizad|situad)[oa]\s+n[ao]\s+"
               + PARTE_OU_ANDAR + r"\s+" + NIVEL),
    # "aluga(-se)/alugo (somente/apenas) (a/o) parte/andar superior/inferior"
    # — o artigo "a"/"o" é opcional ("Alugo parte de cima de um sobrado" não tem)
    re.compile(r"alug\w*(-se)?\s+(somente\s+|apenas\s+)?((a|o)\s+)?" + PARTE_OU_ANDAR + r"\s+" + NIVEL),
    # "terrea de um sobrado" / "parte térrea de um sobrado, porém independente..."
    re.compile(r"terre[ao]\s+de\s+um\s+sobrado"),
    # "parte do 1º/2º andar/piso/pavimento" — andar por NÚMERO, não só
    # superior/inferior/térreo (NIVEL). Visto na prática: "SOMENTE A PARTE DO
    # 1° ANDAR, COM ENTRADA INDEPENDENTE". "º"/"°" viram formas diferentes
    # depois de _normalizar (1º -> "1o", 1° mantém o símbolo "°"), então os
    # dois precisam entrar no padrão.
    re.compile(r"parte\s+d[ao]\s+\d+\s*[o°]?\s*" + PARTE_OU_ANDAR),
]

ANIMAL = r"\b(animal|animais|pet|pets|cachorro|cachorros|gato|gatos|cao|caes)\b"
# "animais peçonhentos/silvestres/selvagens" é aviso de segurança (bicho venenoso na
# região), não tem nada a ver com aceitar bicho de estimação — não pode contar.
# Também não conta a recusa só de bicho GRANDE ("não aceita pet de grande porte, apenas de
# pequeno porte"): o anúncio aceita pet, com restrição de tamanho — o usuário quer ver.
RESSALVA_NAO_E_SOBRE_PET = (r"(?!\s+(peconhent\w*|silvestr\w*|selvage\w*|venenos\w*"
                            r"|(de\s+)?(grande|medio)s?(\s+e\s+(grande|medio)s?)?\s+porte|grandes?\b|de\s+porte\s+(grande|medio)))")

# Regex em vez de frase fixa, pra cobrir "aceito/aceita/aceitamos/permite/permito/
# permitido/pode/autorizado" sem precisar listar cada conjugação — foi assim que
# "não aceitO pet" (1a pessoa) escapou da lista antiga, que só tinha "não aceitA pet".
VERBO_NEGADO = r"(aceit\w*|permit\w*|pode\w*|autoriz\w*)"
# Entre o "não" e o verbo só cabem auxiliares ("não SERÁ permitido", "não VAI SER aceito",
# "não SE aceita"). Antes cabiam 2 palavras quaisquer, e "Não tem condomínio pode ter pet"
# (que ACEITA pet) era descartado.
AUXILIAR = r"((e|eh|sao|sera|serao|vai|vao|ser|se|esta|estao|foi|sendo)\s+){0,2}"
# Entre o verbo negado e o bicho não pode haver outro verbo de aceitar/poder: em "Não
# aceitamos cheque aceitamos pets" o "não" é do cheque, não do pet.
MEIO = r"(\s+(?!aceit|permit|pode|autoriz|bem)\w+){0,3}"
PADROES_NAO_ACEITA_ANIMAIS = [
    re.compile(r"\bnao\s+" + AUXILIAR + VERBO_NEGADO + MEIO + r"\s+" + ANIMAL + RESSALVA_NAO_E_SOBRE_PET),
    # "animais não são aceitos", "pets não permitidos", "pet não é bem-vindo": particípio,
    # ou verbo que fecha a frase ("pet não aceita"). "pet não aceita fiador" NÃO conta —
    # aí o "não aceita" é de outra coisa (frases coladas sem pontuação).
    re.compile(ANIMAL + RESSALVA_NAO_E_SOBRE_PET + r"\s+nao\s+" + AUXILIAR
               + r"(aceitos|aceitas|permitid[oa]s?|autorizad[oa]s?|bem[- ]vind[oa]s?)\b"),
    re.compile(ANIMAL + RESSALVA_NAO_E_SOBRE_PET + r"\s+nao\s+(e|eh|sao|sera|serao)\s+(aceit[oa]s?)\b"),
    re.compile(ANIMAL + RESSALVA_NAO_E_SOBRE_PET + r"\s+nao\s+" + AUXILIAR + r"(aceit\w*|permit\w*|pode\w*)\s*$"),
    re.compile(r"proibid[oa]s?\s+(a\s+entrada\s+de\s+|ter\s+|criar\s+)?" + ANIMAL + RESSALVA_NAO_E_SOBRE_PET),
    re.compile(r"\bsem\s+" + ANIMAL + RESSALVA_NAO_E_SOBRE_PET + r"\b"),
    re.compile(r"\bnao\s+se\s+aceita\w*" + MEIO + r"\s+" + ANIMAL + RESSALVA_NAO_E_SOBRE_PET),
]

# As regras de texto valem dentro de UMA frase. Sem isso, duas frases inofensivas em linhas
# seguidas viravam exclusão: "…na parte inferior" + "Casa 3 quartos…" (= "parte inferior
# casa") ou "Aceita pet" + "Não aceita fiador" (= "pet não aceita").
_SEPARADOR_DE_FRASE = re.compile(r"[\n\r.;!?•|]+|\s[-–—*]\s")


def _frases(texto_normalizado: str) -> list[str]:
    frases = [re.sub(r"\s+", " ", f).strip() for f in _SEPARADOR_DE_FRASE.split(texto_normalizado)]
    return [f for f in frases if f]


# Cidades/RAs que o usuário não quer ver (mesmo as que tecnicamente são RA do
# DF, tipo Itapoã/Santa Maria/São Sebastião — o pedido foi por essas 7 em
# específico, não pela fronteira oficial DF x entorno-GO). Nomes já no formato
# normalizado que cidades.extrair() devolve.
CIDADES_EXCLUIDAS = {
    "Formosa", "Itapoã", "Luziânia", "Santa Maria", "São Sebastião",
    "Valparaíso de Goiás", "Águas Lindas de Goiás",
}


def motivo_exclusao(
    titulo: str,
    descricao: str = "",
    link: str = "",
    cidade: str = "",
    exigir_imovel_inteiro: bool = True,
    exigir_aceita_pet: bool = True,
    preco_num: float = 0,
    preco_max: int = 0,
) -> str:
    if cidade in CIDADES_EXCLUIDAS:
        return "cidade fora do que interessa"
    # o preço guardado é aluguel + condomínio (procurador/nucleo/condominio.py), que só é conhecido
    # depois de abrir o anúncio — a busca filtra pelo aluguel, aqui fecha o corte
    if preco_max and preco_num and float(preco_num) > preco_max:
        return "acima do preço (aluguel + condomínio)"

    if titulo_e_propaganda(titulo):
        return MOTIVO_PROPAGANDA
    if PADRAO_NAO_E_CASA_TITULO.search(_normalizar(titulo)):
        return "não é casa"
    if link and PADRAO_NAO_E_CASA_LINK.search(_normalizar(link)):
        return "não é casa"

    frases = _frases(_normalizar(f"{titulo}\n{descricao}"))

    if exigir_imovel_inteiro:
        for frase in frases:
            if any(termo in frase for termo in TERMOS_PARTE_DO_IMOVEL):
                return "aluga só parte do imóvel"
            if any(padrao.search(frase) for padrao in PADROES_ANDAR_OU_PARTE):
                return "aluga só parte do imóvel"

    if exigir_aceita_pet:
        for frase in frases:
            if any(padrao.search(frase) for padrao in PADROES_NAO_ACEITA_ANIMAIS):
                return "não aceita animais"

    return ""

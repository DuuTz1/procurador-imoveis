"""Normaliza o nome da cidade/região administrativa pra um valor consistente,
já que cada site escreve isso de um jeito (maiúsculo, sem acento, ordem diferente)."""
import re
import unicodedata

NOMES = {
    "BRASILIA": "Brasília",
    "GAMA": "Gama",
    "TAGUATINGA": "Taguatinga",
    "BRAZLANDIA": "Brazlândia",
    "SOBRADINHO": "Sobradinho",
    "SOBRADINHO II": "Sobradinho II",
    "PLANALTINA": "Planaltina",
    "PARANOA": "Paranoá",
    "NUCLEO BANDEIRANTE": "Núcleo Bandeirante",
    "CEILANDIA": "Ceilândia",
    "GUARA": "Guará",
    "GUARA I": "Guará",
    "GUARA II": "Guará",
    "CRUZEIRO": "Cruzeiro",
    "SAMAMBAIA": "Samambaia",
    "SANTA MARIA": "Santa Maria",
    "SAO SEBASTIAO": "São Sebastião",
    "RECANTO DAS EMAS": "Recanto das Emas",
    "LAGO SUL": "Lago Sul",
    "LAGO NORTE": "Lago Norte",
    "RIACHO FUNDO": "Riacho Fundo",
    "RIACHO FUNDO II": "Riacho Fundo II",
    "VICENTE PIRES": "Vicente Pires",
    "AGUAS CLARAS": "Águas Claras",
    "SUDOESTE": "Sudoeste/Octogonal",
    "OCTOGONAL": "Sudoeste/Octogonal",
    "SUDOESTE/OCTOGONAL": "Sudoeste/Octogonal",
    "VARJAO": "Varjão",
    "PARK WAY": "Park Way",
    "SCIA": "SCIA/Estrutural",
    "ESTRUTURAL": "SCIA/Estrutural",
    "JARDIM BOTANICO": "Jardim Botânico",
    "JARDINS MANGUEIRAL": "Jardim Botânico",
    "TAQUATINGA": "Taguatinga",  # grafia errada que aparece no QuintoAndar
    # bairros que os sites citam sem a RA (só os de RA inequívoca — "Setor Oeste",
    # "Setor Tradicional" etc. existem em várias RAs e ficam de fora de propósito)
    "PONTE ALTA": "Gama",
    "ARAPOANGA": "Planaltina",
    "MESTRE D'ARMAS": "Planaltina",
    "MESTRE DARMAS": "Planaltina",
    "JARDIM RORIZ": "Planaltina",
    "AREAL": "Águas Claras",
    "ITAPOA": "Itapoã",
    "VILA PLANALTO": "Vila Planalto",
    "FERCAL": "Fercal",
    "CANDANGOLANDIA": "Candangolândia",
    "ARNIQUEIRA": "Arniqueira",
    "SOL NASCENTE": "Sol Nascente/Pôr do Sol",
    "POR DO SOL": "Sol Nascente/Pôr do Sol",
    # entorno (GO)
    "AGUAS LINDAS DE GOIAS": "Águas Lindas de Goiás",
    "VALPARAISO DE GOIAS": "Valparaíso de Goiás",
    "LUZIANIA": "Luziânia",
    "NOVO GAMA": "Novo Gama",
    "CIDADE OCIDENTAL": "Cidade Ocidental",
    "FORMOSA": "Formosa",
    "SANTO ANTONIO DO DESCOBERTO": "Santo Antônio do Descoberto",
    "PADRE BERNARDO": "Padre Bernardo",
    "COCALZINHO DE GOIAS": "Cocalzinho de Goiás",
    "ALEXANIA": "Alexânia",
    "ALPHAVILLE": "Cidade Ocidental",  # Alphaville Brasília fica em Cidade Ocidental (GO)
}


# Coordenadas aproximadas do centro de cada cidade/RA — só pra dar uma ideia de
# localização no mapa, não é o endereço exato do imóvel.
CENTROIDES = {
    "Brasília": (-15.7939, -47.8828),
    "Gama": (-16.0193, -48.0656),
    "Taguatinga": (-15.8326, -48.0567),
    "Brazlândia": (-15.6693, -48.2000),
    "Sobradinho": (-15.6528, -47.7897),
    "Sobradinho II": (-15.6486, -47.7719),
    "Planaltina": (-15.6206, -47.6547),
    "Paranoá": (-15.7742, -47.7719),
    "Núcleo Bandeirante": (-15.8697, -47.9694),
    "Ceilândia": (-15.8153, -48.1075),
    "Guará": (-15.8244, -47.9769),
    "Cruzeiro": (-15.7911, -47.9394),
    "Samambaia": (-15.8747, -48.0819),
    "Santa Maria": (-16.0000, -48.0000),
    "São Sebastião": (-15.8975, -47.7772),
    "Recanto das Emas": (-15.9058, -48.0656),
    "Lago Sul": (-15.8461, -47.8494),
    "Lago Norte": (-15.7297, -47.8611),
    "Riacho Fundo": (-15.8797, -48.0197),
    "Riacho Fundo II": (-15.9083, -48.0500),
    "Vicente Pires": (-15.8189, -48.0031),
    "Águas Claras": (-15.8378, -48.0261),
    "Sudoeste/Octogonal": (-15.7972, -47.9294),
    "Varjão": (-15.7069, -47.8600),
    "Park Way": (-15.9000, -47.9436),
    "SCIA/Estrutural": (-15.7811, -48.0031),
    "Jardim Botânico": (-15.8694, -47.7908),
    "Itapoã": (-15.7458, -47.7492),
    "Vila Planalto": (-15.7833, -47.8567),
    "Fercal": (-15.6000, -47.7500),
    "Candangolândia": (-15.8489, -47.9317),
    "Arniqueira": (-15.8500, -48.0164),
    "Sol Nascente/Pôr do Sol": (-15.8206, -48.1364),
    "Águas Lindas de Goiás": (-15.7550, -48.2778),
    "Valparaíso de Goiás": (-16.0656, -47.9856),
    "Luziânia": (-16.2522, -47.9500),
    "Novo Gama": (-16.0322, -48.0286),
    "Cidade Ocidental": (-16.0781, -47.9308),
    "Formosa": (-15.5372, -47.3344),
    "Santo Antônio do Descoberto": (-15.9525, -48.2661),
    "Padre Bernardo": (-15.4408, -48.2953),
    "Cocalzinho de Goiás": (-15.8083, -48.7844),
    "Alexânia": (-16.0836, -48.5039),
}


def centroide(cidade: str) -> tuple[float, float] | None:
    return CENTROIDES.get(cidade)


def _chave(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.upper())
    return "".join(c for c in texto if not unicodedata.combining(c)).strip()


def normalizar(bruto: str) -> str:
    bruto = (bruto or "").strip()
    if not bruto:
        return ""
    # "Taguatinga Norte", "Ceilandia Norte"... caem na RA conhecida em vez de
    # virar uma "cidade" nova sem coordenada no mapa
    return NOMES.get(_chave(bruto)) or _reconhecer_ra(bruto) or bruto.title()


def _reconhecer_ra(texto: str) -> str | None:
    """Procura o nome de uma RA conhecida dentro de um texto livre, preferindo
    o casamento mais específico (ex.: "Sobradinho II" antes de "Sobradinho")."""
    chave = _chave(texto)
    melhor: tuple[str, str] | None = None
    for chave_nome, nome in NOMES.items():
        if chave_nome in chave and (melhor is None or len(chave_nome) > len(melhor[0])):
            melhor = (chave_nome, nome)
    return melhor[1] if melhor else None


def extrair(site: str, localizacao: str) -> str:
    """Extrai e normaliza a cidade a partir do texto de localização de cada site."""
    cidade = _extrair(site, localizacao)
    if cidade and cidade not in CENTROIDES:
        # cidade que não conhecemos ("Setor Industrial", "Sul"...): o mais comum é
        # bairro e cidade em ordem trocada — procura uma RA no endereço inteiro
        cidade = _reconhecer_ra(localizacao) or cidade
    return cidade


# nomes que os sites usam pro DF inteiro, não pra uma cidade/RA específica
GENERICOS = {"Brasília", "Distrito Federal"}


def _extrair(site: str, localizacao: str) -> str:
    if not localizacao:
        return ""
    partes = [p.strip() for p in localizacao.split(",") if p.strip()]
    if not partes:
        return ""

    if site == "DF Imóveis":
        # "Endereço, Bairro, CIDADE" — mas a CIDADE costuma vir só "BRASILIA" e a
        # RA de verdade (ex: JARDIM BOTANICO) fica no pedaço anterior; sem isso
        # o anúncio caía no centro de Brasília no mapa.
        cidade = normalizar(partes[-1])
        if cidade in GENERICOS and len(partes) > 1:
            return _reconhecer_ra(partes[-2]) or "Brasília"
        return cidade

    primeira = normalizar(partes[0])
    if primeira in GENERICOS and len(partes) > 1:
        # Vários sites (OLX, ZAP...) agrupam o DF inteiro sob "Brasília" (o
        # WImóveis às vezes sob "Distrito Federal") e só dizem a RA de verdade no
        # segundo pedaço, às vezes entre parênteses: "Brasília, Taguatinga Norte
        # (Taguatinga)". Sem isso, quase tudo virava "Brasília".
        match = re.search(r"\(([^)]+)\)", partes[1])
        candidato = match.group(1) if match else partes[1]
        ra = _reconhecer_ra(candidato)
        if ra:
            return ra
        return "Brasília"

    return primeira  # "Cidade, Bairro (Sub-bairro)"


# "Setor Leste" existe no Gama e na Vila Estrutural; o ZAP escreve só "Brasília, Setor Leste"
# (o OLX escreve "(Gama)"/"(Vila Estrutural)"). Sem RA no card a cidade fica "Brasília", e o
# anúncio some do filtro de cidade e cai no centro do mapa. A descrição da página do anúncio
# costuma dizer onde fica ("no Gama/DF"): só com essa evidência explícita vira Gama.
_BAIRROS_AMBIGUOS_GAMA = {"SETOR LESTE"}
_EVIDENCIA_GAMA = re.compile(
    r"(?<!novo )\bgama\s*[/\-–]\s*df\b|\bgama\s+leste\b|\b(?:no|em|do)\s+gama\b(?!\s+shopping)", re.I)


def refinar_cidade(cidade: str, localizacao: str, descricao: str) -> str:
    """Resolve "Brasília" genérico pelo texto do anúncio quando o bairro é ambíguo
    (hoje só "Setor Leste" -> Gama). Qualquer outro caso devolve a cidade como veio."""
    if cidade != "Brasília" or not descricao:
        return cidade
    if not any(_chave(p) in _BAIRROS_AMBIGUOS_GAMA for p in (localizacao or "").split(",")):
        return cidade
    if "estrutural" in _chave(descricao).lower() or not _EVIDENCIA_GAMA.search(descricao):
        return cidade
    return "Gama"


def bairro(site: str, localizacao: str) -> str:
    """Extrai o bairro (pra comparar anúncios com mais precisão que só a cidade)."""
    if not localizacao:
        return ""
    partes = [p.strip() for p in localizacao.split(",") if p.strip()]
    if len(partes) < 2:
        return ""

    bruto = partes[-2] if site == "DF Imóveis" else partes[1]
    bruto = re.sub(r"\(.*?\)", "", bruto).strip()  # remove sub-bairro entre parênteses
    return normalizar(bruto)

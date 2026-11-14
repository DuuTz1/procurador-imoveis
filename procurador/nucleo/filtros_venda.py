"""Filtros pra descartar anúncios de venda que não interessam.

Versão enxuta de procurador/nucleo/filtros.py: pet e "aluga só parte do imóvel" são conceitos
de aluguel, não existem em anúncio de venda — o descarte aqui é de tipo errado
(apartamento/kitnet aparecendo numa busca de casa), reaproveitando os mesmos
padrões que o filtro de aluguel já usa pra isso, e de preço enganoso (anúncio
"parcelado" onde o preço mostrado na busca é só a parcela, não o valor total —
visto bastante em lote no ZAP: "Venda R$ 1.599" quando na real é entrada de
R$ 60mil + 160 parcelas de R$ 1.599, ou seja, uns R$ 300mil no total). Não dá
pra calcular o valor total de forma confiável (fica variando "a partir de" e
o formato muda de anúncio pra anúncio), então em vez de mostrar um preço que
engana quem tá filtrando por preço, o anúncio é descartado."""
import re

from procurador.nucleo.filtros import (_normalizar, PADRAO_NAO_E_CASA_TITULO, PADRAO_NAO_E_CASA_LINK,
                     titulo_e_propaganda, MOTIVO_PROPAGANDA)

PADRAO_PRECO_PARCELADO = re.compile(r"\bparcela")


def motivo_exclusao(titulo: str, tipo_imovel: str = "casa", link: str = "", descricao: str = "") -> str:
    if titulo_e_propaganda(titulo):
        return MOTIVO_PROPAGANDA
    if tipo_imovel == "casa":
        if PADRAO_NAO_E_CASA_TITULO.search(_normalizar(titulo)):
            return "não é casa"
        if link and PADRAO_NAO_E_CASA_LINK.search(_normalizar(link)):
            return "não é casa"

    texto = _normalizar(f"{titulo} {descricao}")
    if "entrada" in texto and PADRAO_PRECO_PARCELADO.search(texto):
        return "preço mostrado é só a parcela, não o valor total"

    return ""

# Procurador de Imóveis

Busca casas para alugar no DF em vários sites (OLX, DF Imóveis, Invicta Imóveis, QuintoAndar,
ZAP Imóveis, WImóveis, Chaves na Mão, Netimóveis), junta tudo numa única página local com
fotos e filtros, e descarta anúncios que só alugam parte do imóvel/lote ou não aceitam
animais.

> **Estrutura:** o código está em `procurador/` (`nucleo`, `portais`, `jobs`, `manutencao`, `web`, `qualidade`),
> os testes em `tests/` e **tudo o que o sistema gera fica em `dados/`** (fora do git). Os comandos são
> `python -m procurador.<...>`, rodados na raiz. Mapa completo e como migrar uma instalação antiga:
> [docs/arquitetura.md](docs/arquitetura.md).

Tem também uma variação pra **comprar** casa ou lote/terreno — ver "Variação: comprar
casa ou lote/terreno" mais abaixo.

## Uso

A página fica em **http://localhost:8001/anuncios.html** (ou `http://<ip-da-máquina>:8001/anuncios.html`
de outro aparelho na mesma rede), servida por um serviço systemd que já fica sempre rodando
(veja "Rodar de tempo em tempo" abaixo). Ela se recarrega sozinha a cada 1 hora.

## Recursos da página

- **Filtros**: busca por texto, cidade, preço, quartos, site, ordenar por mais recentes/preço.
- **Favoritar (★) / Descartar (✕) / Marcar como visto (👁)** — em cada card. Visto também é
  marcado sozinho quando você clica pra abrir o anúncio. Tudo isso fica salvo no navegador
  (localStorage), então é por aparelho — não sincroniza entre celular e computador.
- **"Novo desde sua última visita"** — compara a data de cada anúncio com a última vez que
  a página carregou nesse navegador e destaca (borda verde + selo) o que apareceu desde então.
  Na primeira visita não tem com o que comparar, então não destaca nada.
- **Mapa** (botão "Ver no mapa") — pins aproximados por bairro/RA (Leaflet + OpenStreetMap,
  sem chave de API).
- **Possível duplicata** — quando o mesmo imóvel parece estar anunciado em mais de um site
  (mesma cidade + bairro + preço + quartos + metragem).

Pra rodar uma busca manualmente:

```bash
./.venv/bin/python -m procurador.jobs.aluguel
```

Isso busca os anúncios novos, salva tudo em `dados/anuncios.csv`, completa as fotos que ainda
estavam faltando e gera `dados/anuncios.html`.

## Ajustar os filtros de busca

Pela página **http://localhost:8001/configuracao.html** (link "⚙ Configuração"
no topo de `dados/anuncios.html`): preço máximo, quartos mínimo, e liga/desliga os
dois filtros de exclusão (não aceita animais / só parte do imóvel-lote). Salva
em `dados/config.json` e vale a partir da próxima busca — o botão "Salvar e buscar
agora" já dispara uma busca na hora (roda `procurador/jobs/aluguel.py` direto), sem esperar o
timer de 1h.

Preço e quartos são aplicados na hora de buscar (anúncio fora da faixa nem é
salvo), então baixar o mínimo só traz anúncio novo pra trás disso — o que já
tinha sido descartado antes não reaparece sozinho, precisa de uma busca nova.
Os filtros de texto (pet / imóvel inteiro) ficam em `procurador/nucleo/filtros.py`, se quiser
mexer nas regras em si (não só ligar/desligar).

## Rodar de tempo em tempo

Cinco serviços systemd (usuário, sem precisar de root):

- `procurador-imoveis-web.service` — serve as páginas em `http://localhost:8001` (sempre ativo).
- `procurador-imoveis-scan.timer` — roda `procurador/jobs/aluguel.py` (aluguel, busca em todos os sites) de
  hora em hora, das 5h às 23h — pausado de madrugada (meia-noite às 5h), pra já ter dado
  atualizado às 6h sem gastar buscas à toa enquanto ninguém tá olhando.
- `procurador-imoveis-venda-scan.timer` — roda `procurador/jobs/venda.py` (casa e lote/terreno à
  venda) de 3 em 3 horas, às 05:05, 08:05, 11:05, 14:05, 17:05, 20:05 e 23:05 — logo depois
  do scan de aluguel da mesma hora (que leva 2-4 min), pra que a busca de venda (70-108 min
  segurando a trava) atrase no máximo o aluguel da hora seguinte, nunca dois. O serviço tem
  `After=procurador-imoveis-scan.service`: se os dois forem disparados juntos (ex.: retomada
  depois de o PC ficar desligado), o aluguel roda primeiro.
- `procurador-imoveis-olx-completar.timer` — roda `procurador/jobs/olx_completar.py` a cada 20 minutos,
  só pra ir completando fotos/descrição pendentes do OLX de aluguel (ver seção abaixo).
- `procurador-imoveis-venda-completar.timer` — roda `procurador/jobs/completar_venda.py` às :15 e :45
  (5h–23h), com prazo de 12 min: vai completando fotos/descrição dos anúncios de venda
  pendentes. A busca de venda traz milhares de anúncios por vez e o scan sozinho só
  completa algumas centenas — enquanto a descrição não é checada, os filtros de texto
  (parcela, "não é casa", financiamento) não valem pra aquele anúncio.

```bash
# ver status
systemctl --user status procurador-imoveis-web.service
systemctl --user status procurador-imoveis-scan.timer
systemctl --user status procurador-imoveis-venda-scan.timer
systemctl --user status procurador-imoveis-olx-completar.timer
systemctl --user status procurador-imoveis-venda-completar.timer

# ativar os timers (se ainda não estiverem ativos)
systemctl --user enable --now procurador-imoveis-scan.timer
systemctl --user enable --now procurador-imoveis-venda-scan.timer
systemctl --user enable --now procurador-imoveis-olx-completar.timer

# forçar uma busca agora, fora do horário do timer
systemctl --user start procurador-imoveis-scan.service
systemctl --user start procurador-imoveis-venda-scan.service

# ver o log da última busca
journalctl --user -u procurador-imoveis-scan.service -n 50
journalctl --user -u procurador-imoveis-venda-scan.service -n 50
journalctl --user -u procurador-imoveis-olx-completar.service -n 50
```

Pra mudar o horário/intervalo, edite `OnCalendar=*-*-* 05..23:00:00` (busca completa)
ou `OnUnitActiveSec=20min` (completar do OLX) no `.timer` correspondente em
`~/.config/systemd/user/` e rode `systemctl --user daemon-reload`. O formato do
`OnCalendar` é o `systemd.time(7)` — por exemplo, `05..23:00:00` roda de hora em
hora das 5h às 23h; pra rodar 24h de novo, seria só `*:00:00`.

O intervalo de auto-refresh da página (1h) é o parâmetro `horas_refresh` em
`gerar_pagina.gerar()` — independente do intervalo dos scans em si.

Os dois scans (`procurador/jobs/aluguel.py` e `procurador/jobs/olx_completar.py`) usam uma trava de arquivo
(`procurador/nucleo/bloqueio.py` → `dados/.scan.lock`) pra nunca escrever no `dados/anuncios.csv` ao mesmo
tempo — se um já estiver rodando quando o outro tentar começar, o segundo
simplesmente desiste dessa vez e tenta de novo no próximo horário.

## Anúncio removido / preço total

Anúncio que já apareceu antes mas some da busca do site por 2 vezes seguidas
(`LIMITE_AUSENTE` em `procurador/jobs/aluguel.py`) é marcado como "anúncio removido" e some da página
— evita mostrar imóvel que já foi alugado/despublicado. Salvaguardas (todas vieram
de anúncio válido sumindo da página por engano):
- só conta ausência se a busca **chegou ao fim de verdade** — cada scraper expõe
  `ULTIMA_BUSCA_COMPLETA` (False se parou no limite de páginas, em erro ou bloqueio);
- busca vazia ou com menos da metade dos ativos conhecidos também não conta
  (`busca_incompleta` em `procurador/jobs/aluguel.py`) — o OLX às vezes devolve 0 do nada;
- anúncio "removido" que volta a aparecer na busca é restaurado sozinho.

QuintoAndar entra na checagem pela lista completa de ids no ar
(`ULTIMOS_IDS_NO_AR`), já que `buscar_anuncios` dele só devolve os novos.

## Filtros na própria URL de busca

Cada site lista todos os preços por padrão; sem filtro na URL o scan esgotava o
limite de páginas antes de chegar no que interessa (e o que passava do limite
nunca era visto). Os filtros abaixo foram todos **testados contra o total que o
site informa** — cuidado ao mexer, a semântica varia de site pra site:

| Site | Preço | Quartos | Observação |
|---|---|---|---|
| OLX | `pe=` | `ros=` é **exato** (5 = 5+) → pede `ros=3&ros=4&ros=5` | |
| DF Imóveis | `valorfinal=` (com folga 1,5×) | `quartos=` exato (5 = 5+) → uma busca por valor | o preço indexado nem sempre é o do card |
| ZAP | `precoMaximo=` (folga 1,2×) | `quartos=3` exato, `4` = 4+ → `3,4` | lote: `areaMinima`/`areaMaxima` |
| WImóveis | `price=,N` | caminho `/mais-de-3-quartos` = 3+ | paginação é `page=N` (`pagina=` é ignorado!) |
| Netimóveis | API `Listagem/Buscar`, `valorImovelMax` | `quartos` = mínimo | HTTP puro, sem navegador |

O corte exato de preço/quartos continua sendo feito em Python, pelo preço do card.

## Verificação (harness)

```bash
./.venv/bin/python -m procurador.qualidade.verificar                   # dados salvos + logs + regressões (rápido, só lê)
./.venv/bin/python -m procurador.qualidade.verificar --so-online zap   # testa um site ao vivo
```

Procura anúncio que deveria aparecer e não aparece (e o contrário): busca que não
chega ao fim, "removido" que está no ar, cidade classificada errado, filtro com
furo, distribuição suspeita (ex: todos com 3 quartos = filtro de URL errado).
Sai com código 1 se achar algo grave.

O preço mostrado e filtrado no aluguel é **aluguel + condomínio** (`procurador/nucleo/condominio.py`;
IPTU fica de fora, muitos anúncios nem informam). O condomínio só é conhecido depois de
abrir o anúncio, então a busca filtra pelo aluguel e `completar_fotos` fecha o total e
reaplica o preço máximo (`filtros.motivo_exclusao`). O aluguel original fica em
`preco_aluguel` (nunca soma duas vezes) e o preço mostra a composição ao passar o mouse.
`procurador/manutencao/backfill_condominio.py` aplica isso nos anúncios já salvos.

O preço do QuintoAndar é o **custo total mensal** (`totalCost`: aluguel + IPTU +
seguro + taxa de serviço), não só o aluguel "de vitrine" — é isso que realmente
se paga por mês. Os outros sites mostram o valor de aluguel anunciado mesmo
(não têm um campo de custo total estruturado pra usar).

## Condomínio: estados e política de rechecagem

No aluguel o preço mostrado é aluguel + condomínio quando o condomínio é conhecido. O estado
fica em `condominio_status` (colunas novas `condominio_status`, `condominio_tentativas`,
`condominio_proxima`; CSV antigo sem elas continua legível — vazio = PENDENTE, `condominio`
preenchido = CONFIRMADO). Só CONFIRMADO grava número em `condominio`/`preco_num`.

| Estado | Significa | Rechecagem (`procurador/nucleo/condominio.py`) |
|---|---|---|
| CONFIRMADO | condomínio extraído (R$ 0 só se a página diz R$ 0) | nunca |
| NAO_INFORMADO | página carregou, a fonte não informa o valor | a cada 14 dias |
| FALHA_EXTRACAO | erro técnico, timeout, página vazia | 1 h, 4 h, 12 h, 24 h; a partir da 5ª falha só 1x por semana |
| BLOQUEADO | a fonte impediu o acesso | a fonte inteira espera 6 h |
| PENDENTE | ainda não tentado | na próxima execução |

Na página de aluguel há três situações: custo total confirmado dentro do teto; **custo total
pendente** (aluguel dentro do teto, condomínio não confirmado — selo laranja, `*` no preço,
filtro "Custo total", contador separado e pino laranja no mapa; nunca descartado
automaticamente); e acima do teto (descartado: o aluguel sozinho já passa de R$ 3.800, ou o
total confirmado passa). O QuintoAndar já traz o custo total. `procurador/manutencao/backfill_condominio.py`
respeita essa política (`--limite`, `--pausa`, fonte por prefixo) e faz backup antes de gravar.

## Testes de interface (navegador real)

`./.venv/bin/python -m tests.testes_interface` (Playwright/Chromium, somente leitura) gera uma página a
partir de um CSV de cenários de preço e confere filtros, contador, cards, paginação, mapa
(marcadores e popups) e o selo de custo total pendente; depois repete as checagens de
consistência na página real em `localhost:8001` e abre a página de venda. `--sem-vivo` roda só
a fixture. Sem rede para o Leaflet, os testes de mapa aparecem como PULADO.

## Cobertura: o que a auditoria de 28/10 provou e corrigiu

- **ZAP perdia ~2/3 dos cards** (57 resultados declarados pelo site, 18 lidos): o navegador não renderiza
  os cards fora da tela e o `innerText` deles vem vazio, embora o conteúdo esteja no DOM. O scraper
  descartava esses cards em silêncio e ainda marcava a busca como completa (então anúncios vivos
  chegavam a ser dados como removidos). Agora a leitura usa os nós de texto como plano B e, se algum
  card continuar sem preço, a busca é marcada incompleta (ausência não conta). Vale para aluguel e venda.
- **Invicta**: página 1 sem cards só é "fim" se o próprio site diz 0 imóveis; sem isso a busca é incompleta.
- **"Setor Leste" sem RA** (ZAP) ficava como "Brasília" (fora do filtro Gama e no centro do mapa).
  `cidades.refinar_cidade` resolve para Gama só com evidência explícita na descrição ("no Gama/DF",
  "Gama Leste"), e não quando cita "Estrutural", "Novo Gama" ou só "Gama Shopping".
- **Alertas de `procurador/qualidade/verificar.py` sobre buscas com 0 resultados** agora separam: 0 recente (últimas 3
  execuções) = ALTO; 0 antigo sem marcação de busca incompleta (falha silenciosa) = MÉDIO; 0 antigo com a
  busca marcada incompleta (nenhum anúncio removido por causa dele) = BAIXO, com as datas listadas.
- Testes: `procurador/qualidade/verificar.py` (classificação de logs, Invicta, `refinar_cidade`) e `tests/testes_interface.py`
  (leitura de cards do ZAP não renderizados).

## Harness: "todo anúncio que deveria aparecer está aparecendo?"

`./.venv/bin/python -m procurador.qualidade.harness_anuncios` roda quatro camadas sem acessar site nenhum e sem gravar
nos dados (uns 2 min): **filtros** (corpus de frases + ~10 mil variações contra o filtro),
**pipeline** (ciclo de vida de anúncios com portais falsos: preço muda, teto muda, link muda, some,
volta, detalhe falha), **base** (invariantes do `dados/anuncios.csv` com a configuração de hoje) e
**pagina** (Chromium: todo elegível tem card, card = CSV, filtros não perdem ninguém, mapa).
Com `--rede` acrescenta a contraprova nos portais (anúncio no ar fora da base, marcado como
removido, preço defasado) e relê a descrição de quem foi oculto por texto — o trecho que disparou
cada exclusão fica em `harness_cache/revisao_ocultos_por_texto.txt` para revisão. Relatório em
`dados/relatorio_harness.md`; código de saída 1 se houver achado GRAVE.

A cada busca, `main.atualizar_existentes` traz para a base o que mudou no portal em anúncio já
conhecido (aluguel, título, quartos, link, cidade) e reavalia as exclusões que só dependem do card
e do `dados/config.json` — mudar o teto de preço passa a valer também para quem já estava na base.
As regras de texto (pet / parte do imóvel) valem dentro de uma frase (linha ou trecho entre pontos).

## DF Imóveis: como funciona e o que esperar

O DF Imóveis barra acesso automatizado com a verificação anti-robô do Cloudflare ("Just a moment…",
HTTP 403). O que o sistema faz, e o que ele **não** faz:

- **Abre um Chromium comum, com janela** (o modo invisível é barrado), com a identidade padrão do navegador:
  sem user-agent trocado nem disfarce. Numa máquina **sem tela** (servidor, WSL, contêiner) ele sobe sozinho um
  **Xvfb**, uma tela virtual sem janela nenhuma. O instalador instala o `xvfb` se faltar (Debian/Ubuntu: `sudo apt install xvfb`).
  Sem Xvfb a busca desse portal sai incompleta e a página diz o motivo.
- **Não contorna a verificação.** Mesmo assim, na prática o site entrega a primeira página e pede a verificação
  já na segunda: o sistema registra o bloqueio em `dados/dfimoveis_bloqueio.json` e só tenta de novo depois de
  6 h, 12 h e então a cada 24 h. **A cobertura desse portal é parcial**, em qualquer máquina.
- **Nada some por causa disso.** Busca incompleta não conta ausência: anúncios do portal já salvos continuam na
  página, sem serem removidos nem atualizados.
- **A página avisa.** Enquanto o DF Imóveis estiver bloqueado, sem tela ou com a última busca incompleta, as páginas
  de aluguel e de venda mostram um aviso no topo com o motivo e um link para a importação. A mesma explicação aparece no
  fim da instalação.
- **O que funciona para ter a lista completa: importar pelo seu navegador.** Abra
  `http://localhost:8001/dfimoveis_receber.html`, arraste o botão para a barra de favoritos, abra no seu navegador as
  buscas do DF Imóveis (e, se quiser, os anúncios) e clique no favorito em cada página. Quem navega é você; o sistema só
  lê o que você abriu. Também dá para salvar as páginas em `dados/importar_dfimoveis/` e rodar
  `./.venv/bin/python -m procurador.jobs.importar_dfimoveis`.

## Verificação de existência das páginas

`procurador/jobs/verificar_paginas.py` abre o link de cada anúncio ativo e confere se a página ainda existe no
portal (HTTP 404/410, "Anúncio não encontrado", "não está mais publicado", "vendido/alugado ou
indisponível", redirecionamento pra página de indisponível ou pra home). Página inexistente vira
"anúncio removido" (visível no filtro "Excluídos pelo sistema"); bloqueio anti-robô e erro de rede
não removem ninguém. Roda sozinho no fim de cada busca de aluguel (40 anúncios por rodada, no máx.
6 do OLX; cada anúncio é revisto no máximo 1x por dia) e à mão com
`./.venv/bin/python -m procurador.jobs.verificar_paginas [--limite N] [--limite-olx N] [--venda] [--link URL]`.
O resultado fica nas colunas `pagina_status` / `pagina_verificada_em`. O DF Imóveis é pulado
enquanto estiver bloqueado.

## Auditoria: "por que esse imóvel não apareceu?"

Cada busca grava uma linha por portal em `dados/execucoes.jsonl` (`run_id`, estado, encontrados, novos,
removidos, restaurados, ativos exibidos, descartes por motivo, detalhes ok/falhos, duração). Estados:
`concluida`, `incompleta` (parou antes do fim), `suspeita` (vazia ou < metade dos ativos), `falha`
(exceção — o portal é registrado e a busca segue pros outros; o serviço termina com erro no systemd).
Só `concluida` conta ausência para marcar "removido".

```bash
./.venv/bin/python -m procurador.qualidade.auditar anuncio <url|id>       # em que etapa o anúncio está (descartado/removido/exibido) e por quê
./.venv/bin/python -m procurador.qualidade.auditar regiao "gama leste"    # tudo que a base sabe da região, por portal e estado
./.venv/bin/python -m procurador.qualidade.auditar execucoes [portal]     # histórico por portal + anomalias
./.venv/bin/python -m procurador.qualidade.auditar consistencia           # CSV x HTML: todo elegível está na página?
./.venv/bin/python -m procurador.qualidade.verificar                      # dados + logs + testes de regressão
```

Limites conhecidos: a base só guarda o que foi persistido. Anúncio que a busca nunca trouxe não deixa
rastro (`procurador/qualidade/auditar.py anuncio` diz "nunca persistido"); pra provar ausência, compare com a página de
resultados do portal. Condomínio que o anúncio não informa NÃO vira R$ 0: o campo fica em branco (não confirmado), o
card ganha o aviso "Condomínio não confirmado" e o anúncio não é descartado. Página de detalhe que não
carrega NÃO conta como checada: o anúncio fica pendente e é tentado de novo. Os CSVs e o HTML são gravados
de forma atômica (arquivo temporário + `os.replace`).

## Por que as fotos completas demoram a aparecer (OLX)

Pra pegar TODAS as fotos de um anúncio (não só a foto de capa) e a descrição completa
(usada pelos filtros de pet/imóvel inteiro) é preciso abrir a página individual dele. O
OLX bloqueia (Cloudflare) depois de poucas visitas seguidas — geralmente só 1 ou 2 por
execução — então o programa completa só alguns anúncios por vez e para assim que percebe
o bloqueio, sem travar nem perder o que já foi feito.

Como isso é bem mais lento que a taxa de anúncios novos chegando, tem dois mecanismos
pra dar conta do backlog:
- A fila prioriza o anúncio **mais antigo pendente primeiro** (por `encontrado_em`), não
  o mais novo — assim todo anúncio eventualmente passa pelo filtro completo, em vez do
  backlog nunca furar a fila porque anúncio novo sempre entra na frente.
- `procurador-imoveis-olx-completar.timer` roda esse completar sozinho a cada 20 minutos
  (em vez de só dentro do scan completo de 1h), então o total de tentativas por dia é bem
  maior — o backlog esvazia bem mais rápido do que esperando só pelo `procurador/jobs/aluguel.py`.

Até um anúncio ter a descrição completa checada, ele já aparece na página mesmo assim
(com a foto de capa e o filtro baseado só no título) — só não teve ainda a chance de ser
excluído por algo que só aparece na descrição (tipo "não aceita pet" escrito no meio do
texto, não no título).

DF Imóveis, Invicta, QuintoAndar e Chaves na Mão não têm essa proteção, então lá as fotos
e a descrição completa já saem prontas na primeira vez. O Chaves na Mão, em especial, é o
mais barato de todos — os dados de preço/quartos/banheiros/área já vêm prontos em JSON na
própria página de busca (nem precisa abrir anúncio por anúncio pra isso), só a descrição
completa (pros filtros de pet/imóvel inteiro) que precisa da página de detalhe.

## ZAP Imóveis e WImóveis: bloqueio mais forte que o do OLX

Esses dois bloqueiam (Cloudflare) já na **segunda** requisição dentro da mesma sessão de
navegador — bem mais agressivo que o OLX, que aguenta várias visitas seguidas antes de
bloquear. A saída (`procurador/portais/cloudflare_forte.py`) foi abrir um **contexto de navegador novo**
(cookies e fingerprint do zero) a cada página de listagem e a cada anúncio individual —
testado na prática, isso evita o bloqueio, porque cada visita parece a primeira pro
Cloudflare. O custo é cada página/anúncio demorar um pouco mais (abrir e fechar um
contexto novo toda vez).

Os dois aceitam filtro de preço/quartos na URL (ver "Filtros na própria URL de
busca"); o corte exato ainda é feito em Python. O WImóveis tem uma API JSON de busca,
mas ela é bloqueada (Cloudflare 403) pro navegador automatizado — por isso lê o HTML.

O WImóveis, em especial, tem bastante casa de padrão mais alto no DF (muitos anúncios
acima de R$ 8.000) — com o filtro de preço até R$ 3.800 da configuração, o volume que
sobra de lá tende a ser pequeno mesmo, isso é esperado.

## Netimóveis: sem proteção, mas React (precisa de navegador) e inventário pequeno

Não tem Cloudflare. A busca usa a API JSON que a própria página chama
(`POST /Listagem/Buscar`), por HTTP puro: aceita preço máximo, quartos mínimos e
área, e pagina de verdade. Antes o scraper lia só os 21 primeiros cards renderizados —
na venda de casa (392 no total) eram todos caros e a busca voltava sempre 0. O
catálogo de aluguel no DF é pequeno e caro (às vezes só 1 anúncio passa no filtro de
R$ 3.800), isso é esperado. O detalhe do anúncio ainda usa Playwright.

## Variação: comprar casa ou lote/terreno

Mesma base do sistema de aluguel, rodando em paralelo: `procurador/jobs/venda.py` busca casa e
lote/terreno **à venda** nos mesmos sites, salva num CSV separado (`dados/anuncios_venda.csv`)
e gera uma página própria, **http://localhost:8001/anuncios_venda.html** — as duas páginas
têm um link uma pra outra no topo ("Ver imóveis à venda" / "Ver imóveis para alugar").

- **Configuração**: http://localhost:8001/configuracao_venda.html (preço máximo, quartos
  mínimo — só vale pra casa — e área mínima/máxima do lote em m² — só vale pra lote/terreno).
  Fica em `dados/config_venda.json`, separado do `dados/config.json` do aluguel.
- **Filtro de tipo**: a página de venda tem um filtro "Tipo" (Casa / Lote-Terreno) que os
  anúncios de aluguel não têm, já que lá é sempre casa.
- **Sem filtro de pet/imóvel inteiro**: são conceitos de aluguel, não existem em anúncio de
  venda — `procurador/nucleo/filtros_venda.py` só descarta tipo errado (apartamento aparecendo numa busca de
  casa), ver `procurador/nucleo/filtros.py` pra comparação.
- **Área construída vs. terreno**: em vários sites (DF Imóveis, Invicta, Netimóveis...) o
  campo de área que aparece no card da busca é a área **construída**, não o terreno — o
  terreno (geralmente maior) só aparece mencionado no texto livre da descrição, se aparecer.
  Quando a descrição menciona ("Terreno 900 m²", "terreno...com 150 m²" etc.), o card mostra
  os dois valores ("300 m² constr. · terreno 900 m²"); quando não menciona, mostra só o que
  tem. Isso só é preenchido depois que a descrição completa é buscada (`detalhe_ok`), não na
  primeira vez que o anúncio aparece. Não afeta o filtro de área mín./máx. de lote da
  configuração, que só vale pra anúncio de tipo lote (onde a área já é o terreno, não tem
  essa ambiguidade).
- **Nem todo site tem categoria de lote/terreno própria**: OLX e QuintoAndar entram só com
  casa (o OLX não tem uma categoria de terreno confiável — o slug "óbvio" cai num fallback
  genérico sem filtrar nada de verdade, testado na prática; o QuintoAndar não lista terreno
  cru). Os outros 6 sites (DF Imóveis, Invicta, ZAP, WImóveis, Chaves na Mão, Netimóveis)
  têm os dois tipos.
- **Roda sozinho a cada 3h**, das 5h05 às 23h05 (`procurador-imoveis-venda-scan.timer`,
  5 min depois do scan de aluguel — os dois usam a mesma trava de arquivo; o aluguel tem
  prioridade, ver "Rodar de tempo em tempo").
- Cada scraper aceita `modo="aluguel"/"venda"` e `tipo_imovel="casa"/"lote"` nas funções de
  busca (default é o comportamento de aluguel original, sem quebrar `procurador/jobs/aluguel.py`) — pra achar a
  URL/categoria de venda e lote de cada site, o slug "óbvio" (tipo trocar "aluguel" por
  "venda" na URL) às vezes está errado (ver o caso do OLX e do ZAP acima); vale testar contra
  o site de verdade antes de confiar num padrão novo.

## Estrutura

- `procurador/portais/olx_scraper.py`, `procurador/portais/dfimoveis_scraper.py`, `procurador/portais/invicta_scraper.py`, `procurador/portais/quintoandar_scraper.py`,
  `procurador/portais/zap_scraper.py`, `procurador/portais/wimoveis_scraper.py`, `procurador/portais/chavesnamao_scraper.py`, `procurador/portais/netimoveis_scraper.py`
  — um módulo por site. Cada um expõe
  `buscar_anuncios(...)` (lista de anúncios com um esquema comum: id, site, titulo, preco,
  preco_num, localizacao, cidade, quartos, banheiros, area_m2, link, imagem) e
  `buscar_detalhe(link)` (fotos completas + descrição, usado pra completar a galeria e
  aplicar os filtros de texto).
- `procurador/portais/cloudflare_forte.py` — helper de navegador (contexto novo por página) usado pelo ZAP
  e WImóveis.
- `procurador/nucleo/cidades.py` — normaliza o nome da cidade/RA (cada site escreve diferente).
- `procurador/nucleo/filtros.py` — decide se um anúncio de aluguel deve ser descartado, pelo título e/ou
  descrição (pet, imóvel inteiro). `procurador/nucleo/filtros_venda.py` é a versão enxuta pra venda (só
  tipo errado, sem pet/imóvel inteiro — ver "Variação: comprar casa ou lote/terreno").
- `procurador/nucleo/config.py` — parâmetros de aluguel (`dados/config.json`, preço máximo, quartos mínimo,
  liga/desliga dos filtros de pet e imóvel inteiro) e de venda (`dados/config_venda.json`,
  preço máximo, quartos mínimo, área mín./máx. do lote), num módulo só.
- `procurador/nucleo/store.py` — lê/grava o CSV (schema comum a todos os sites e aos dois modos).
- `procurador/web/gerar_pagina.py` — gera a página de anúncios (com os filtros, carrossel de fotos e
  auto-refresh), parametrizada por `caminho_csv`/`caminho_html`/título/etc — usada tanto
  por `procurador/jobs/aluguel.py` (`dados/anuncios.html`) quanto por `procurador/jobs/venda.py` (`dados/anuncios_venda.html`).
- `configuracao.html` / `configuracao_venda.html` — páginas pra editar `dados/config.json` /
  `dados/config_venda.json` (falam com `procurador/web/servidor.py` via `/api/config` e `/api/config-venda`).
- `procurador/web/servidor.py` — servidor web (substitui o `python -m http.server`): serve os arquivos
  estáticos e a API de configuração/busca manual dos dois modos.
- `procurador/nucleo/bloqueio.py` — trava de arquivo pra `procurador/jobs/aluguel.py`, `procurador/jobs/venda.py` e `procurador/jobs/olx_completar.py`
  nunca escreverem no CSV ao mesmo tempo (uma trava só, compartilhada pelos três).
- `procurador/jobs/olx_completar.py` — só completa fotos/descrição pendentes do OLX (aluguel), roda a
  cada 20min (ver "Por que as fotos completas demoram a aparecer").
- `procurador/jobs/aluguel.py` — script principal do aluguel, roda cada site e depois gera `dados/anuncios.html`.
- `procurador/jobs/venda.py` — o mesmo, pro modo venda (casa e lote/terreno), gera `dados/anuncios_venda.html`.

## Adicionar outro site

Crie `<site>_scraper.py` com:
- `SITE = "Nome do Site"`
- `buscar_anuncios(preco_max, quartos_min) -> list[dict]` (mesmo esquema de campos dos
  outros scrapers, incluindo `cidade` via `cidades.extrair(SITE, localizacao)`)
- `buscar_detalhe(link) -> {"fotos": [...], "descricao": str, "bloqueado": bool}`
  (`bloqueado=True` só se o site passar a bloquear as visitas, pra parar sem insistir)
- `ULTIMA_BUSCA_COMPLETA` (global do módulo): `True` só quando a busca chegou ao fim
  de verdade (página vazia ou total informado pelo site atingido). Sem isso, um anúncio
  que ficou além do limite de páginas seria marcado como "removido".
- Antes de confiar num filtro de URL, compare o total que o site informa com e sem ele
  — "quartos=3" já significou "exatamente 3" em dois sites diferentes.

Se o site não tem proteção anti-robô, chame `processar_site_simples(modulo, limite_fotos=N)`
em `procurador/jobs/aluguel.py`, do mesmo jeito que DF Imóveis/Invicta/QuintoAndar. Se bloquear pouco (tipo o
OLX), siga o padrão do bloco do OLX em `procurador/jobs/aluguel.py` (uma sessão de navegador reaproveitada,
com `abrir_navegador()` do Playwright). Se bloquear forte, ou até um `curl` simples já
levar 403 (tipo ZAP/WImóveis), o scraper pode gerenciar o próprio navegador internamente
usando `procurador/portais/cloudflare_forte.py` (contexto novo por página) e ainda assim encaixar no padrão
`processar_site_simples`, como `procurador/portais/zap_scraper.py`/`procurador/portais/wimoveis_scraper.py` fazem.

Viva Real tem a mesma base do ZAP (mesma empresa, Grupo OLX) — o mesmo approach do
`procurador/portais/zap_scraper.py` provavelmente funciona lá também, não testado ainda. Netimóveis e Chaves
na Mão carregam os resultados via rolagem infinita (JS) numa API própria diferente,
precisam de mais investigação antes de dar pra implementar.

## Buscas em paralelo (aluguel × venda)

Desde 13/11/2026 aluguel e venda rodam ao mesmo tempo (`procurador/nucleo/bloqueio.py`):

- `trava_scan(base="aluguel" | "venda")` — uma trava por base de dados (`dados/.scan.lock` e
  `.scan.lock.venda`). Dois jobs da mesma base nunca gravam o mesmo CSV juntos; aluguel não
  espera mais a venda. A auditoria usa `base="todas"` e segura as duas.
- `trava_portal("OLX" | "DF Imóveis")` — um processo por vez nesses dois portais (os que
  bloqueiam robô), pra o paralelo não dobrar o ritmo de visitas. Quem encontra o portal
  ocupado espera até 20 min e, se continuar ocupado, pula o portal naquela rodada (sem
  contar ausência de ninguém). Os demais portais correm juntos.
- Dentro de uma mesma busca os portais continuam um depois do outro.

## Rodar a sua própria cópia (repositório privado)

O repositório tem só o código. Os dados (anúncios, histórico, preferências, token de aviso)
nascem na sua máquina e ficam fora do git (`.gitignore`): cada pessoa roda a **sua** instância,
com a própria configuração, e os portais enxergam o IP de quem roda.

1. Clone: `git clone git@github.com:DuuTz1/procurador-imoveis.git` (precisa ter sido convidado).
2. Instale e suba: `bash instalar_e_rodar.sh` (Linux/Mac) ou `instalar_e_rodar.bat` (Windows).
   No Linux com systemd, para as buscas rodarem sozinhas em segundo plano:
   `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/playwright install chromium`,
   depois `bash deploy/instalar_systemd.sh`.
3. Abra http://localhost:8001/configuracao.html: preço, quartos, filtros e de quanto em quanto
   tempo a busca roda. O padrão está em `procurador/nucleo/config.py`; `dados/config.json` é criado ao salvar.
4. Avisos no Telegram (opcional): crie um bot no @BotFather, copie `notificacoes.example.json`
   para `dados/notificacoes.json`, cole o token, mande uma mensagem ao bot e rode
   `.venv/bin/python -m procurador.jobs.notificar --configurar`. Nunca versione esse arquivo.

Uso responsável: o sistema não contorna CAPTCHA nem verificação anti-robô dos portais; ao ver o
desafio ele registra o bloqueio e espera. Não aumente a frequência das buscas nem a
concorrência sem necessidade, e respeite os termos de uso de cada site.

## Proteção contra vazamento (gancho de pré-commit)

`deploy/hooks/pre-commit` barra, antes do commit, arquivos de dados/segredo (`dados/notificacoes.json`,
CSVs, logs, `.venv`...), arquivos grandes ou binários e conteúdo com token, chave, e-mail, IP ou
caminho pessoal; também recusa o valor real do seu `dados/notificacoes.json` mesmo fora de qualquer padrão.
Ative uma vez por clone com `bash deploy/instalar_hooks.sh`. Conferir tudo sem commitar:
`python3 deploy/hooks/pre-commit --tudo`. Testes: `python3 -m tests.testes_hook`.

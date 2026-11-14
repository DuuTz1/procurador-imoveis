# Arquitetura

O código é um pacote Python (`procurador/`); tudo o que o sistema **gera** vive em outra pasta (`dados/`), fora do git. Quem usa só precisa saber duas coisas: os comandos são `python -m procurador.<...>` rodados na raiz do repositório, e os dados ficam em `dados/`.

## Mapa de pastas

```
procurador-imoveis/
├── README.md  LEIA-ME.txt  requirements.txt  instalar_e_rodar.sh/.bat
├── procurador/                    # o código
│   ├── nucleo/                    # regras e infraestrutura compartilhadas (não depende de ninguém)
│   │   ├── caminhos.py            #   ÚNICO lugar que sabe onde estão código e dados
│   │   ├── store.py               #   leitura/gravação do CSV (colunas, migração de cabeçalho)
│   │   ├── filtros.py  filtros_venda.py   #   o que exclui um anúncio (regras determinísticas)
│   │   ├── condominio.py          #   estados do condomínio e política de rechecagem
│   │   ├── cidades.py             #   cidade/bairro/RA e coordenadas aproximadas
│   │   ├── config.py  agenda.py   #   preferências e intervalo das buscas automáticas
│   │   ├── bloqueio.py            #   travas (por base e por portal)
│   │   └── execucoes.py           #   registro de cada busca (execucoes.jsonl)
│   ├── portais/                   # um módulo por portal + o navegador "Cloudflare forte"
│   │   └── olx_ dfimoveis_ invicta_ quintoandar_ zap_ wimoveis_ chavesnamao_ netimoveis_scraper.py
│   ├── jobs/                      # pontos de entrada: o que os timers e o instalador executam
│   │   ├── aluguel.py  venda.py   #   as duas buscas completas
│   │   ├── olx_completar.py  completar_venda.py   #   completam fotos/descrição em lotes pequenos
│   │   ├── verificar_paginas.py   #   confere se a página do anúncio ainda existe
│   │   ├── importar_dfimoveis.py  #   importa páginas do DF Imóveis enviadas pelo navegador
│   │   └── notificar.py           #   aviso no Telegram
│   ├── manutencao/                # correções e backfills pontuais (rodam à mão)
│   ├── web/                       # servidor local + gerador das páginas
│   │   ├── servidor.py  gerar_pagina.py
│   │   └── estaticos/             #   configuracao*.html, dfimoveis_receber.html, status_busca.js
│   ├── qualidade/                 # verificar, auditar e o harness pesado
│   └── instalacao.py              # instalador usado por instalar_e_rodar.*
├── tests/                         # testes de interface, auditoria, gancho e migração
├── deploy/                        # modelos systemd, instalador, gancho de pré-commit
├── docs/
└── dados/                         # (fora do git) CSVs, páginas geradas, histórico, estado, logs, config e token
```

## Regras de dependência

`nucleo` não importa nada do resto. `portais` usam só `nucleo`. `web` usa `nucleo` (e o servidor, o portal DF Imóveis, só na importação). `jobs` usam `nucleo`, `portais` e `web`; hoje `venda`, `olx_completar` e `completar_venda` reaproveitam funções de `jobs.aluguel` (`completar_fotos`, `atualizar_presenca`...), um acoplamento que vale desfazer movendo essas funções para o núcleo. `manutencao` e `qualidade` podem usar tudo; ninguém importa `manutencao` nem `qualidade`.

## Onde ficam os dados

`procurador/nucleo/caminhos.py` define `RAIZ` (a pasta do repositório) e `pasta_dados()`: `dados/` na raiz, ou o caminho da variável de ambiente `PROCURADOR_DADOS`. Os módulos leem isso **na importação**, então a variável precisa estar definida antes de iniciar o programa. Nenhum módulo monta caminho de dado a partir de `__file__`. Dentro de `dados/`: `anuncios*.csv` e `anuncios*.html`, `execucoes.jsonl`, `config*.json`, `notificacoes*.json`, `dfimoveis_bloqueio.json`, `quintoandar_ids_vistos*.txt`, `olx_cidade_revisada.txt`, `rechecagem_descricoes.json`, `.scan.lock*`, `.portal_*.lock`, `busca_manual_*.log`, e as pastas `backups/`, `importar_dfimoveis/` e `harness_cache/`.

## Servidor web

Serve só (1) as páginas fixas de `procurador/web/estaticos/` e (2) `anuncios.html` e `anuncios_venda.html` de `dados/`, nas mesmas URLs de sempre (`/anuncios.html`, `/configuracao.html`, `/dfimoveis_receber.html`, `/status_busca.js`, `/api/...`). **CSVs, `notificacoes.json` (token do bot), logs e código respondem 404**; pastas não são listadas e `/` redireciona para `/anuncios.html`. Antes, o servidor expunha a pasta inteira do projeto na rede local.

## Como rodar

| Antes | Agora (na raiz do repositório) |
|---|---|
| `python main.py` | `python -m procurador.jobs.aluguel` |
| `python main_venda.py` | `python -m procurador.jobs.venda` |
| `python olx_completar.py` / `completar_venda.py` | `python -m procurador.jobs.olx_completar` / `...completar_venda` |
| `python servidor.py` | `python -m procurador.web.servidor` |
| `python verificar.py` / `auditar.py ...` | `python -m procurador.qualidade.verificar` / `...auditar ...` |
| `python harness_anuncios.py` | `python -m procurador.qualidade.harness_anuncios` |
| `python testes_interface.py` | `python -m tests.testes_interface` |
| `python -m unittest testes_auditoria` | `python -m unittest tests.testes_auditoria` |
| `python instalar.py` | `python -m procurador.instalacao` |

## Mapa antigo → novo

| Antes (raiz) | Depois |
|---|---|
| `store filtros filtros_venda cidades condominio config agenda execucoes bloqueio` | `procurador/nucleo/` (mesmo nome) |
| `*_scraper.py`, `cloudflare_forte.py` | `procurador/portais/` (mesmo nome) |
| `main.py`, `main_venda.py` | `procurador/jobs/aluguel.py`, `procurador/jobs/venda.py` |
| `olx_completar completar_venda verificar_paginas importar_dfimoveis notificar` | `procurador/jobs/` (mesmo nome) |
| `backfill_* aplicar_filtro_propaganda corrigir_titulos_zap rechecar_descricoes` | `procurador/manutencao/` (mesmo nome) |
| `servidor.py`, `gerar_pagina.py` | `procurador/web/` |
| `configuracao*.html`, `dfimoveis_receber.html`, `status_busca.js` | `procurador/web/estaticos/` |
| `verificar.py auditar.py harness_anuncios.py` | `procurador/qualidade/` |
| `instalar.py` | `procurador/instalacao.py` |
| `testes_*.py` | `tests/` |
| `anuncios*.csv/html`, `execucoes.jsonl`, `config*.json`, `notificacoes*.json`, estado, logs, `backups/`, `importar_dfimoveis/`, `harness_cache/` | `dados/` |

Os nomes dos arquivos foram mantidos (inclusive o sufixo `_scraper`) de propósito: o diff é só movimentação e `import`, sem renomear funções nem variáveis. `main` e `main_venda` mantêm o apelido nos pontos de uso (`from procurador.jobs import aluguel as main`).

## Migrar uma instalação que já roda (layout antigo)

`procurador/manutencao/migrar_layout.py` move os dados soltos na raiz para `dados/`: idempotente, com `--simular`, sem sobrescrever (conflito vira aviso e código de saída 2) e abortando se alguma trava de busca estiver ocupada.

1. Parar os timers e o serviço web; confirmar que nenhuma busca está rodando.
2. Trazer o código novo (`git switch reorganizacao`, ou o merge em `main`).
3. `python -m procurador.manutencao.migrar_layout --simular`, conferir, e então sem `--simular`.
4. `bash deploy/instalar_systemd.sh` (regrava os serviços chamando `python -m procurador.jobs.*`).
5. Religar timers e serviço web; conferir `http://localhost:8001/anuncios.html` e o próximo scan.

Voltar atrás: o `mv` é só renomeação; basta mover os arquivos de `dados/` de volta para a raiz e voltar ao commit anterior.

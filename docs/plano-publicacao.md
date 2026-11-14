# Plano de publicação: Procurador de Imóveis no GitHub (proposta, a aprovar)

Objetivo: o projeto passa a viver em `DEV/procurador-imoveis`, num repositório **privado** no seu GitHub, que você compartilha só com pessoas escolhidas e que elas conseguem rodar por conta própria.

"Pronto" = um clone limpo, feito por outra pessoa em outra máquina, instala e sobe as duas páginas; nenhum token, dado de anúncio ou caminho seu aparece no repositório; e o que roda hoje aqui continua rodando sem interrupção.
Cada marco só avança com seu gate verde. Sem datas: o ritmo é o dos testes.

## O que verifiquei antes de planejar (14/11/2026)

| Fato | Consequência |
|---|---|
| `gh` (GitHub CLI) não está instalado; git sem `user.name`/`user.email`; `~/.ssh` sem chave | Antes de qualquer push há pré-requisitos seus (M0) |
| O projeto **não é** um repositório git | Sem histórico para limpar; o 1º commit precisa nascer limpo |
| 39 arquivos `.py` (~10 mil linhas), `requirements.txt`, `instalar_e_rodar.sh/.bat`, `LEIA-ME.txt`, `README.md` | O instalador para outras pessoas já existe |
| `notificacoes.json` guarda o **token do bot do Telegram** e o seu chat_id | Nunca entra no repositório; entra um `notificacoes.example.json` vazio |
| `config.json` / `config_venda.json` | Preferências suas; os padrões já estão em `config.py`, então ficam fora |
| 355 MB na pasta: `.venv` 167 MB, `backups/` 98 MB, `anuncios_venda.csv` 46 MB, `anuncios_venda.html` 38 MB | Dados e ambiente ficam fora; o repositório deve ficar abaixo de 5 MB |
| 5 serviços systemd em `~/.config/systemd/user/` apontam para `~/Documents/procurador-imoveis` | Mover a pasta sem cuidado quebra os timers (resolvido em M1 com um atalho) |
| Os scrapers **não** contornam bloqueio de portal (regra sua) | Mais um motivo para o repositório ser privado, não público |

## Marcos

| Marco | Entrega | Prova (gate) |
|---|---|---|
| M0 | **Pré-requisitos (você)**: instalar o GitHub CLI, entrar na conta pelo navegador, configurar nome e e-mail do git | `gh auth status` logado; `git config user.name` e `user.email` preenchidos |
| M1 | **Mover o projeto para `DEV/`** com os dados dentro e deixar um atalho (link simbólico) no caminho antigo, para os timers, o `.venv` e o serviço web seguirem funcionando sem mudar nada | Nenhuma busca rodando na hora; backup do código e do estado feito antes; depois do movimento o servidor responde em `:8001`, o `.venv` roda `main.py --help`-equivalente e o próximo timer dispara normalmente |
| M2 | **Higiene antes do 1º commit**: `.gitignore`, `notificacoes.example.json`, modelos dos serviços systemd (com `__DIR__` no lugar do caminho), seção "Rodar o seu" no README, aviso de uso responsável dos portais | `git status` não lista dado nenhum; varredura de segredos (token do Telegram, e-mails, caminhos pessoais) sem achados nos arquivos rastreados; tamanho do repositório < 5 MB |
| M3 | **Teste de clone limpo**: clonar numa pasta vazia, criar `.venv` novo, rodar `testes_interface.py --sem-vivo`, a camada offline do harness e `testes_auditoria` | Tudo verde fora da sua pasta; se depender de algo local seu, o teste acusa e a gente corrige |
| M4 | **Criar o repositório privado e subir** (`gh repo create ... --private`), com a proteção de varredura de segredos do GitHub ligada | Eu confirmo com você antes do push; depois listo os arquivos do repositório no GitHub e confiro que não há dado nem token |
| M5 | **Compartilhar com pessoas específicas**: convidar cada pessoa como colaboradora, só com leitura (pode clonar) ou também escrita (pode propor mudanças) | A pessoa aceita o convite e clona; sem convite, o repositório dá 404 |
| M6 | **Guia para quem recebe**: cada pessoa roda a **sua** instância, com a própria configuração e, se quiser avisos, o próprio bot do Telegram | Uma pessoa de teste segue só o README e chega às duas páginas funcionando |
| M7 | **Rotina**: commits pequenos, nunca dados; um gancho de pré-commit que barra token e CSV | Tentar commitar `notificacoes.json` ou um CSV é recusado |

## O que vai e o que não vai para o repositório

**Vai:** todos os `.py`, `requirements.txt`, páginas `configuracao*.html`, `dfimoveis_receber.html`, `status_busca.js`, instaladores, `README.md`, `LEIA-ME.txt`, `docs/`, os modelos de serviço systemd e os `*.example.json`.

**Não vai (`.gitignore`):**
- Segredos e configuração pessoal: `notificacoes.json`, `notificacoes_enviadas.json`, `config.json`, `config_venda.json`
- Dados: `anuncios*.csv`, `anuncios*.html`, `execucoes.jsonl`, `importar_dfimoveis/`, `rechecagem_descricoes.json`, `quintoandar_ids_vistos*.txt`, `olx_cidade_revisada.txt`, `dfimoveis_bloqueio.json`
- Ambiente e lixo: `.venv/`, `__pycache__/`, `backups/`, `harness_cache/`, `relatorio_harness.*`, `*.log`, `*.lock`, `.scan.lock*`, `.portal_*.lock`, `procurador-imoveis.zip`

## Como o compartilhamento funciona

- O repositório é **privado**. Só quem você convidar (pelo nome de usuário do GitHub) vê o código.
- Compartilhar o código **não** compartilha a sua instância: nada de dados, preferências nem avisos seus vai junto. Quem recebe roda o seu, com o IP e a configuração dela.
- Papel recomendado: **leitura**. Quem quiser sugerir mudança faz um fork ou me pede para abrir uma proposta; você decide o que entra. Escrita só para quem você confia para mexer no código.
- Se um dia o token do Telegram vazar: `/revoke` no @BotFather gera outro, e o antigo deixa de valer na hora.

## Execução

- M0 é seu (precisa de login no navegador; eu não digito senha nem token).
- M1 e M4 eu faço **em sequência**, cada um só depois de você dizer "pode", porque mexem no que roda e no que fica público.
- Em M2, as peças independentes (`.gitignore` + varredura, modelos systemd, README) podem ir em **sessões paralelas**; M3 só começa quando as três terminarem.

## Perguntas abertas

1. Qual é o seu nome de usuário no GitHub e como quer chamar o repositório? (proposta: `procurador-imoveis`)
2. Quem são as pessoas (usuário do GitHub de cada uma) e com qual papel, leitura ou escrita?
3. Qual e-mail quer nos commits? Proposta: o endereço `noreply` do próprio GitHub, para o seu e-mail real não ficar público no histórico.
4. Quer licença no repositório? Proposta: nenhuma (todos os direitos reservados), já que é privado e para pessoas específicas.
5. Mover a pasta agora (M1) ou depois de o repositório estar no ar? Proposta: agora, com o atalho no caminho antigo, para não existirem duas cópias divergindo.

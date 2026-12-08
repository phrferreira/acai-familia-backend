# Açaí Família — Backend

FastAPI + SQLAlchemy 2 + PostgreSQL, em Clean Architecture
(`interfaces → application → domain`; `infrastructure` implementa as portas).

## Estrutura

```text
app/
├── config.py            # Settings
├── bootstrap/           # composition root: liga portas às implementações
├── domain/<modulo>/     # entidades e regras puras (sem frameworks)
├── application/         # casos de uso + portas (Protocol); unit_of_work.py = transação
├── infrastructure/      # persistence/<modulo>/{models,repository}, security, exportacao, redis
└── interfaces/http/     # routers, schemas, deps, errors, middleware
```

Regras: dependências apontam para dentro; routers só recebem casos de uso (nunca importam
`infrastructure`); módulos conversam por casos de uso/portas na mesma `UnitOfWork`.
Novo módulo com tabelas: registrar o modelo em `infrastructure/persistence/registry.py`.

## Rodando

```bash
cp .env.example .env          # edite SECRET_KEY
docker compose up --build     # Postgres + Redis + migrate (1x) + API + worker de manutenção
docker compose exec api python -m scripts.create_admin
```

Local sem Docker (precisa do `.env`):

```bash
uv sync --extra dev   # instala tudo
uv run task db        # só o PostgreSQL
uv run task migrate   # aplica migrations
uv run task admin     # primeiro administrador
uv run task run       # API em http://localhost:8000/docs
uv run python -m app.worker   # worker de manutenção (ou WORKER_EMBUTIDO=true para rodar dentro da API)
```

Sem `REDIS_URL` (só em desenvolvimento/teste) o rate limit e o SSE usam memória
do próprio processo. Em produção o Redis é obrigatório (veja *Produção* abaixo).

Outras tarefas: `uv run task --list` (`test`, `lint`, `fmt`, `types`, `sec`, `check`, `migration "msg"`).

## Qualidade

```bash
ruff check . && ruff format --check . && mypy app && pytest -q && bandit -c pyproject.toml -r app -q && pip-audit
```

### Testes com PostgreSQL

Por padrão os testes rodam em SQLite em memória (rápidos, sem Docker). Os testes marcados com
`@pytest.mark.postgres` precisam de um PostgreSQL real com o schema **migrado pelo Alembic** e só
rodam quando `TEST_DATABASE_URL` está definida; sem ela são *skipped*.

```bash
uv run task db        # sobe o PostgreSQL (docker compose)
DATABASE_URL=postgresql+asyncpg://acai:acai@localhost:5432/acai uv run task migrate
export TEST_DATABASE_URL=postgresql+asyncpg://acai:acai@localhost:5432/acai
uv run pytest -q -m postgres
```

No PowerShell: `$env:TEST_DATABASE_URL = "postgresql+asyncpg://acai:acai@localhost:5432/acai"`.
Cada teste roda numa transação com rollback no final (fixture `pg_session`). O CI sobe o
PostgreSQL 16, roda `alembic upgrade head`, `alembic check` (falha se um model divergir das
migrations) e então os testes.

### Testes com Redis

Os testes `@pytest.mark.redis` (Lua atômico, Pub/Sub, queda do Redis)
exigem um Redis real em `TEST_REDIS_URL` (ex.: `redis://localhost:6379/0`; `docker compose up -d redis`)
e são *skipped* sem ela. O CI sobe um Redis 7. A política de falha (Redis fora do ar) é testada
sem Redis, apontando para uma porta fechada (`tests/unit/test_redis_politica_de_falha.py`).

### Onde colocar cada teste

| Tipo | Pasta | Banco |
|---|---|---|
| Unitário (regra de negócio, sem I/O de rede) | `tests/unit` | SQLite em memória |
| API (rotas, permissões, validação) | `tests/integration` | SQLite em memória |
| Fluxo ponta a ponta (`@pytest.mark.postgres`) | `tests/e2e` | PostgreSQL migrado pelo Alembic |

Os testes são `async` (pytest-asyncio em modo `auto`, cliente `httpx.AsyncClient`; SQLite via `aiosqlite`).

Helpers em `tests/conftest.py`: `auth_headers(email, papel)` cria o usuário, faz login e devolve o
header `Authorization` (use em vez de repetir login nos testes de API); `pg_client` é a API
completa sobre o PostgreSQL. Cada fase nova deve trazer ao menos um fluxo e2e no formato de
`tests/e2e/test_fluxo_usuarios.py`.

## Já incluído
- Login com JWT (access 15 min + refresh), senha em argon2, resposta uniforme contra enumeração
- Papéis (admin, gerente, atendente, caixa) via `require_roles`
- Rate limit de login em Redis (compartilhado entre réplicas e
  sobrevive a reinício; com Redis fora do ar degradam conforme a tabela de *Produção*)
- Auditoria (`audit_log`), headers de segurança, CORS por lista, limite de body, docs off em produção
- Unit of Work, Alembic, Docker não-root, CI
- API assíncrona de ponta a ponta: FastAPI + SQLAlchemy `AsyncSession` + `asyncpg` (PostgreSQL). Portas, repositórios,
  Unit of Work e casos de uso são `async`; o hash argon2 roda em thread para não travar o event loop.
  A `DATABASE_URL` usa `postgresql+asyncpg://...` (URLs `postgresql://` ou `+psycopg` são convertidas automaticamente).
  O Alembic também roda via engine assíncrona.
- Gestão de usuários:

  | Rota | Quem | |
  |---|---|---|
  | `GET /usuarios` | admin, gerente | lista paginada (`limit` padrão 20, máx. 100; `offset`) com filtros `ativo`, `papel`, `q` |
  | `GET /usuarios/{id}` | admin, gerente | detalhe |
  | `PATCH /usuarios/{id}` | admin | edita `nome`, `email`, `papel` |
  | `POST /usuarios/{id}/desativar` · `/reativar` | admin | liga/desliga o acesso |
  | `POST /usuarios/{id}/redefinir-senha` | admin | define nova senha de outro usuário |
  | `POST /auth/alterar-senha` | qualquer autenticado | troca a própria senha (exige a atual; com limite de tentativas) |

  Regras: sempre resta ao menos um admin ativo; admin não desativa nem rebaixa a si mesmo;
  e-mail único (minúsculas); toda mutação é auditada só com o diff dos campos, sem senha nem hash.

- Cardápio (`domain/cardapio`): leitura para qualquer usuário autenticado, escrita só admin/gerente.

  | Rota | |
  |---|---|
  | `GET/POST /categorias` · `GET/PATCH /categorias/{id}` | nome único (sem diferenciar maiúsculas) |
  | `GET/POST /tamanhos` · `PATCH /tamanhos/{id}` | variações de venda (300 ml, 500 ml...); use um tamanho "Único" para produtos sem variação |
  | `GET/POST /adicionais` · `PATCH /adicionais/{id}` | nome e preço próprios |
  | `GET/POST /produtos` (filtros `categoria_id`, `ativo`, `q`) · `GET/PATCH /produtos/{id}` | nome único dentro da categoria; a resposta traz `precos` por tamanho |
  | `PUT /produtos/{id}/tamanhos/{tamanho_id}` | define ou reajusta o preço do produto naquele tamanho |
  | `POST /{categorias,tamanhos,adicionais,produtos}/{id}/ativar` · `/desativar` | *soft delete*: item inativo some da venda mas continua referenciável por comandas antigas |

  Preço é `Decimal` no domínio e `Numeric(12,2)` no banco (`CHECK preco >= 0`), nunca `float`; na API
  vai e volta como string (`"18.90"`).
- Estoque (`domain/estoque`): **tudo restrito a admin e gerente**.

  | Rota | |
  |---|---|
  | `GET/POST /estoque/insumos` (filtros `abaixo_do_minimo`, `ativo`, `q`) · `GET/PATCH /estoque/insumos/{id}` | unidade fixa (`g`, `kg`, `ml`, `l`, `un`), sem conversão; o saldo nasce em zero e só muda por movimentação |
  | `POST /estoque/insumos/{id}/ativar` · `/desativar` | |
  | `POST /estoque/insumos/{id}/movimentacoes` | `entrada` soma, `saida` subtrai, `ajuste` define o saldo (`quantidade` = contagem física) |
  | `GET /estoque/insumos/{id}/movimentacoes` | histórico paginado, mais recentes primeiro, filtros `tipo`, `de`, `ate` |
  | `GET /estoque/alertas` | insumos ativos com `estoque_atual <= estoque_minimo` (sem notificação ativa) |
  | `GET/PUT /produtos/{id}/tamanhos/{tamanho_id}/ficha-tecnica` | receita por produto **e** tamanho; o PUT substitui tudo de forma atômica (lista vazia limpa) |
  | `GET/PUT /adicionais/{id}/ficha-tecnica` | receita de um adicional (consumo por porção) |

  Regras: quantidades são `Numeric(12,3)`; o histórico (`movimentacoes_estoque`) é imutável, sem
  update nem delete, e guarda `saldo_antes`/`saldo_apos`; saída que deixaria o saldo negativo
  responde 422 `estoque_insuficiente` e não grava nada; `ajuste` com a contagem igual ao saldo
  é rejeitado (422 `valor_invalido`). Cada movimentação trava o insumo com `SELECT ... FOR UPDATE`
  e grava histórico e saldo na mesma transação, então saídas simultâneas não corrompem o saldo.
  Na ficha, o mesmo insumo não repete na receita e insumo/produto/adicional precisam estar ativos
  e o produto precisa ter preço no tamanho.

  Pontos de reuso (usados pelo fechamento de comanda): `uow.estoque.aplicar_saida(insumo_id,
  quantidade, usuario_id, motivo)` aplica a baixa na transação em andamento (quem chama decide o
  `commit`), `uow.ficha_tecnica.obter_ficha_produto/obter_ficha_adicional` leem as receitas e
  `domain.estoque.regras.calcular_consumo(ficha, quantidade_vendida)` devolve `{insumo_id: quantidade}`.

- Comandas (`domain/comandas`): abrir, lançar itens, fechar com baixa de estoque, cancelar e consultar.
  Abrir, lançar/alterar/remover itens e consultar: **admin, gerente, atendente e caixa**.
  Fechar e cancelar: **admin, gerente e caixa** (o atendente lança, mas não fecha).

  | Rota | |
  |---|---|
  | `POST /comandas` | abre (`cliente_nome` obrigatório; `origem` `balcao`/`whatsapp`, `cliente_contato`, `observacao`) |
  | `GET /comandas` | lista paginada (`limit` 1–100, `offset`) com filtros `status`, `origem`, `cliente` (parcial, sem diferenciar maiúsculas), `aberta_por_id`, `de`/`ate` (por `aberta_em`, inclusivos). Abertas: as mais antigas primeiro; demais: da mais recente para a mais antiga |
  | `GET /comandas/{id}` | detalhe com itens, adicionais, subtotais e total; fechada: inclui `pagamentos` e `troco` |
  | `POST /comandas/{id}/itens` | lança `produto_id`, `tamanho_id`, `quantidade` (1–99), `adicionais: [{adicional_id, quantidade}]`, `observacao`; devolve a comanda |
  | `PATCH /comandas/{id}/itens/{item_id}` | altera `quantidade` e/ou `observacao` (`""` limpa) |
  | `DELETE /comandas/{id}/itens/{item_id}` | remove o item (204) |
  | `POST /comandas/{id}/fechar` | **exige** `{"pagamentos": [...]}` (ver Caixa e pagamentos); fecha baixando o estoque; resposta traz `pagamentos`, `troco`, `sessao_caixa_id`, `consumo` e `itens_sem_ficha` |
  | `POST /comandas/{id}/cancelar` | `aberta → cancelada` (`motivo` opcional vai para a auditoria); não mexe no estoque |

  **Preço congelado:** o preço (`produto_tamanhos.preco`, `adicionais.preco`) e os nomes do produto,
  tamanho e adicionais são copiados para o item no lançamento. Reajustar ou renomear o cardápio
  depois não altera comandas existentes. O mesmo produto/tamanho vira linhas separadas (sem mesclar),
  pois podem ter adicionais e observações diferentes. Subtotal do item =
  `(preço + Σ preço do adicional × qtd) × quantidade`.

  **Fechamento** (`FecharComanda`), tudo na mesma `UnitOfWork` e com um único `commit()`:
  1. trava a comanda (`SELECT ... FOR UPDATE`) e confere `aberta` já com o lock (dois fechamentos
     simultâneos se serializam: o segundo recebe 409); recusa comanda sem itens (409 `comanda_vazia`);
  2. calcula o `total` e valida os pagamentos (validação pura, antes de qualquer outro lock);
  3. se `total > 0`, trava a sessão de caixa aberta (sem ela, 409 `caixa_fechado`);
  4. soma o consumo da ficha técnica da comanda inteira (o mesmo insumo vindo de itens/adicionais
     diferentes é somado) e baixa uma vez por insumo, em **ordem crescente de `insumo_id`**, com
     `motivo = "comanda:<id>"`; falta de **qualquer** insumo desfaz tudo e responde 409
     `estoque_insuficiente` com `insumo_id`, `insumo_nome`, `disponivel` e `solicitado`;
  5. grava os pagamentos vinculados à sessão;
  6. grava `status = fechada`, `fechada_em`, `fechada_por_id` e o `total` (snapshot);
  7. audita total, sessão, formas e valores, troco e consumo por insumo.

  **Ordem global de locks: comanda → sessão de caixa → insumos (ids crescentes).** Lançar, alterar e
  remover itens também travam a comanda antes, então nada muda os itens durante um fechamento.
  `fechada` e `cancelada` são estados terminais (sem estorno nem reabertura). **Produto sem ficha
  técnica** fecha sem baixar estoque e é listado em `itens_sem_ficha` (resposta e auditoria).

  A falta de insumo no fechamento responde **409**; já a movimentação manual de estoque continua **422**.

- Caixa e pagamentos (`domain/caixa`): **admin, gerente e caixa** (o atendente não acessa o caixa).
  Só existe **uma sessão de caixa aberta por vez**, garantido por índice único parcial no banco
  (vale mesmo com duas aberturas simultâneas).

  | Rota | |
  |---|---|
  | `POST /caixa/sessoes` | abre com `valor_abertura` (fundo de troco, >= 0) e `observacao?`; já existe uma aberta: 409 `caixa_ja_aberto` |
  | `GET /caixa/sessoes/atual` | sessão aberta com `saldo_dinheiro`, `resumo_por_forma` e movimentos; 404 `nenhuma_sessao_aberta` |
  | `GET /caixa/sessoes` · `GET /caixa/sessoes/{id}` | listagem paginada (`status`, `de`/`ate` por `aberta_em`) e detalhe |
  | `POST /caixa/sessoes/{id}/movimentos` | `tipo` `sangria` (retirada) ou `suprimento` (reforço), `valor` > 0 e `motivo` obrigatório |
  | `POST /caixa/sessoes/{id}/fechar` | `valor_contado` e `observacao?`; congela `valor_esperado`, `valor_contado` e `diferenca` |

  **Pagamento no fechamento da comanda (contrato novo, incompatível com a Fase 2):**
  `POST /comandas/{id}/fechar` passa a exigir o body

  ```json
  { "pagamentos": [
      { "forma": "dinheiro", "valor": "20.00", "valor_recebido": "50.00" },
      { "forma": "pix", "valor": "20.00" } ] }
  ```

  Formas: `dinheiro`, `pix`, `cartao_debito`, `cartao_credito`. A soma dos `valor` deve ser **exatamente**
  o total da comanda (422 `pagamento_diferente_do_total`), sem forma repetida (`forma_repetida`);
  `valor_recebido` só existe em dinheiro e é `>= valor` (`valor_recebido_invalido`,
  `valor_recebido_insuficiente`); o excedente é o troco. Sem body (ou lista vazia) só fecha comanda de
  total zero, que não exige caixa aberto nem grava pagamento. Sem sessão aberta: 409 `caixa_fechado`
  e a comanda segue aberta. Pagamento, baixa de estoque e status da comanda são uma transação só.

  **Gaveta:** `valor_esperado = abertura + Σ dinheiro (valor aplicado, sem o troco) + suprimentos −
  sangrias`; pix e cartão não entram. Sangria que deixaria o saldo negativo: 409
  `saldo_caixa_insuficiente` (as sangrias travam a sessão, então duas simultâneas se enfileiram).
  Fechar o caixa com `diferenca != 0` exige `observacao` (422 `justificativa_obrigatoria`); comandas
  ainda abertas não impedem o fechamento e serão pagas na próxima sessão. Nunca existe pagamento numa
  sessão fechada: `FecharCaixa` e o fechamento de comanda disputam o lock da sessão, e quem perde vê o
  resultado do outro (o pagamento entra no esperado, ou a comanda recebe 409 `caixa_fechado`).

- Financeiro (`domain/financeiro`): **admin e gerente**. Contas a pagar/receber e despesas; a receita
  de vendas vem dos `pagamentos`, não de lançamentos (o fluxo de caixa do dashboard soma as duas fontes).

  | Rota | |
  |---|---|
  | `GET/POST /financeiro/categorias` · `PATCH /financeiro/categorias/{id}` | `tipo` `receita`/`despesa`; nome único por tipo (sem diferenciar maiúsculas); renomeia, ativa e desativa |
  | `POST /financeiro/lancamentos` | `tipo` `pagar` (categoria de despesa) ou `receber` (receita), `descricao`, `valor` > 0, `vencimento`, `categoria_id`, `contraparte?`, `observacao?`; com `baixa: {data_pagamento, forma}` já nasce pago |
  | `GET /financeiro/lancamentos` | paginada; filtros `tipo`, `status`, `categoria_id`, `atrasados`, `vencimento_de`/`vencimento_ate` (inclusivos), `contraparte` (parcial). Pendentes por vencimento crescente; os demais, do mais recente |
  | `GET/PATCH /financeiro/lancamentos/{id}` | detalhe; edição só de `pendente` |
  | `POST /financeiro/lancamentos/{id}/baixar` · `/cancelar` | `pendente → pago` (`data_pagamento`, `forma`) ou `pendente → cancelado` (`motivo?`); ambos terminais |

  **Atrasado não é status gravado:** a resposta traz `atrasado` (derivado de `pendente` e
  `vencimento < hoje`). "Hoje" é a data no fuso da loja, configurado em `TIMEZONE` (padrão
  `America/Sao_Paulo`).

- Dashboard (`domain/dashboard`, `application/dashboard`): **100% leitura, só admin e gerente**
  (caixa e atendente recebem 403; sem token, 401). Nenhum endpoint grava dado, trava linha ou
  audita. Padrão *query service*: o caso de uso valida permissão e período e chama a porta
  `DashboardQueries`; o SQL só filtra, agrupa e soma (`GROUP BY`), e as contas (ticket médio,
  variação, série preenchida, acumulado, cobertura) são funções puras em `domain/dashboard`.

  | Rota (`GET`) | Parâmetros | Resposta |
  |---|---|---|
  | `/dashboard/visao-geral` | – | vendas de hoje vs. mesmo dia da semana anterior, comandas abertas, caixa (saldo em dinheiro em tempo real), contadores de estoque e contas atrasadas |
  | `/dashboard/vendas/resumo` | `de`, `ate` | faturamento, qtd de comandas, ticket médio, itens vendidos, canceladas (informativo) + período anterior e `variacao_pct` |
  | `/dashboard/vendas/serie` | `de`, `ate`, `agrupamento` (`dia`\|`semana`\|`mes`) | uma posição por bucket, com zeros onde não houve venda |
  | `/dashboard/vendas/mais-vendidos` | `de`, `ate`, `limite` (1–50), `ordenar_por` (`quantidade`\|`receita`) | ranking por produto com `participacao_pct` |
  | `/dashboard/vendas/por-forma-pagamento` | `de`, `ate` | as quatro formas sempre presentes (`0.00` se não houve) |
  | `/dashboard/vendas/por-hora` | `de`, `ate` | 24 posições (hora local) |
  | `/dashboard/estoque/critico` | `nivel` (`zerado`\|`critico`), `limit`, `offset` | insumos críticos + `total_zerados`/`total_criticos` |
  | `/dashboard/financeiro/fluxo-caixa` | `de`, `ate`, `agrupamento`, `incluir_projecao` | realizado por bucket, resultado, saídas por categoria e, opcional, projeção |
  | `/dashboard/financeiro/contas` | – | posição de pagar/receber de hoje e os 10 próximos vencimentos |
  | `/dashboard/exportar/{relatorio}` | `formato` (`csv`\|`pdf`), mais os parâmetros do relatório | download de `vendas`, `mais-vendidos`, `formas-pagamento`, `vendas-por-hora`, `estoque-critico` ou `fluxo-caixa` |

  **Exportação.** Usa os mesmos casos de uso (e portanto as mesmas validações e permissão de
  gestor) das consultas acima. O CSV sai em UTF-8 com BOM, separador `;` e vírgula decimal, para o
  Excel em português abrir direto; textos que começam com `=`, `+`, `-` ou `@` recebem um `'` na
  frente (CSV injection). O PDF (fpdf2, fontes embutidas) leva título, período, tabela e totais.

  **Período e fuso.** `de`/`ate` são datas **inclusivas** no fuso `TIMEZONE`. Padrão: últimos 30
  dias até hoje. A consulta usa `[de 00:00 local, ate+1 00:00 local)` convertido para UTC, então uma
  venda às 23:30 de São Paulo (02:30 UTC do dia seguinte) pertence ao dia local. 422
  `periodo_invalido` (o campo `motivo` diz qual): `periodo_invertido`, `periodo_no_futuro`,
  `periodo_longo_demais` (> 366 dias) e `agrupamento_dia_longo_demais` (`dia` só até 92 dias). Só o
  fluxo com `incluir_projecao=true` aceita `ate` no futuro. Período sem venda é 200 com zeros. O
  período anterior tem a mesma duração e vem logo antes. Semana começa na **segunda**; mês é o
  mês-calendário; os buckets das pontas trazem `inicio`/`fim` recortados ao período pedido.

  **O que é venda.** Comanda `fechada`, datada por `fechada_em`, somando o `total` gravado no
  fechamento; nome e preço dos itens vêm do snapshot da comanda (renomear ou reprecificar o produto
  não muda o histórico). `aberta` nunca entra; `cancelada` só aparece em `comandas_canceladas`
  (contada pela data do `cancelar` no `audit_log`, já que a comanda não guarda a data do
  cancelamento). Receita do item = `quantidade × (preço + Σ adicionais)`. Invariante testada, no
  mesmo período: `Σ série == resumo.faturamento == Σ por forma == Σ receita dos itens`.

  **Variação e percentuais.** `variacao_pct` tem 1 casa e é `null` quando o anterior é zero. Dinheiro
  é sempre `Decimal` com 2 casas (string no JSON); percentuais são `Decimal` no cálculo e número no
  JSON. Cada participação é arredondada sozinha, então a soma pode diferir de 100 em até 0,1 por linha.

  **Fluxo de caixa (regime de caixa).** `entradas_vendas` = `pagamentos` das comandas fechadas (todas
  as formas, não só a gaveta); `entradas_outras` = lançamentos `receber` pagos e `saidas` = `pagar`
  pagos, ambos por `data_pagamento`. Sem contagem dupla (venda não gera lançamento). Pendente e
  cancelado nunca entram no realizado; sangria, suprimento e fundo de troco também não. O
  `saldo_acumulado` corre desde o início do período (não há saldo anterior). A projeção (pendentes por
  `vencimento`) vem separada e nunca é somada ao realizado. O resultado é de caixa, **não é lucro**:
  o sistema ainda não guarda custo de insumo.

  **Estoque crítico.** Insumo ativo, com `estoque_minimo > 0` e `estoque_atual <= estoque_minimo`
  (exatamente no mínimo conta). Ordem: zerados, menor `cobertura_pct`, nome. Ordenação e paginação
  são em memória sobre uma única consulta (o conjunto é limitado pelos insumos cadastrados), então os
  contadores valem para todos os críticos, mesmo com `nivel` ou página fora do alcance.

  **Consistência de leitura.** Uma sessão por requisição, `READ COMMITTED`, sem lock: duas consultas
  da mesma resposta podem enxergar instantes ligeiramente diferentes, o que é aceitável para um
  dashboard. Nada de cache. Na visão geral, qualquer falha devolve 500 para a resposta toda (nunca um
  número faltando ou zerado por engano).

  **Desempenho.** Número fixo de consultas por endpoint, independente do volume: 1 em todos, exceto
  `contas` (2: posição + próximos vencimentos) e `visao-geral` (5, reaproveitando as mesmas
  consultas). A migration `0009_dashboard_indices` só cria índices: parcial `comandas (fechada_em)
  WHERE status = 'fechada'`, `itens_comanda (comanda_id, produto_id)` e `lancamentos (status,
  data_pagamento)`. Nos testes com PostgreSQL, as consultas de vendas usam o índice parcial (sem
  `Seq Scan` em `comandas`). Lucro, margem, exportação e cache ficam fora desta fase.

Erros (formato `{code, detail}`): `categoria_nao_encontrada`, `produto_nao_encontrado`,
`tamanho_nao_encontrado`, `adicional_nao_encontrado`, `insumo_nao_encontrado`,
`comanda_nao_encontrada`, `item_comanda_nao_encontrado` (404); `nome_ja_cadastrado`,
`comanda_nao_aberta`, `comanda_vazia`, `estoque_insuficiente` no fechamento (409);
`estoque_insuficiente` na movimentação manual, `ficha_tecnica_invalida`, `valor_invalido` e, nos itens
da comanda, `produto_inativo`, `tamanho_inativo`, `adicional_inativo`, `produto_sem_preco`,
`adicional_repetido` (422). Caixa e financeiro: 404 `sessao_caixa_nao_encontrada`,
`nenhuma_sessao_aberta`, `categoria_financeira_nao_encontrada`, `lancamento_nao_encontrado`; 409
`caixa_ja_aberto`, `caixa_fechado`, `sessao_nao_aberta`, `saldo_caixa_insuficiente`,
`lancamento_nao_pendente`, `categoria_financeira_inativa`; 422 `pagamento_diferente_do_total`,
`forma_repetida`, `valor_recebido_invalido`, `valor_recebido_insuficiente`,
`justificativa_obrigatoria`, `categoria_incompativel`, `valor_invalido`; dashboard: 422
`periodo_invalido` (com `motivo`). Toda escrita é auditada
(`criar`, `atualizar`, `ativar`/`desativar`, `definir_preco`, `movimentar`, `definir_ficha`, `abrir`,
`adicionar_item`, `atualizar_item`, `remover_item`, `fechar`, `cancelar`, `sangria`, `suprimento`,
`baixar`; `abrir_via_whatsapp` com ator nulo só existe em registros antigos). Corpo grande demais:
413 `corpo_grande_demais`.

### Sessões: refresh token com rotação (Fase 6)

O refresh é um JWT cujo `jti` existe na tabela `refresh_tokens` e **só vale uma vez**. Cada login abre
uma *família*; cada `POST /auth/refresh` consome o refresh atual e emite um novo na mesma família
(`SELECT ... FOR UPDATE` serializa duas abas com o mesmo token). **Reutilizar** um refresh já usado ou
revogado revoga a família inteira e grava a auditoria `reuso_refresh_detectado` (sem token). Todo
motivo de falha devolve o mesmo 401 `token_invalido`. Não há janela de tolerância: o front deve fazer
*single-flight* do refresh.

| Evento | Efeito |
|---|---|
| `POST /auth/logout` (`{refresh_token}`, idempotente, 204) | revoga a família do token |
| `POST /auth/logout-todos` (autenticado, 204) | revoga todas as famílias do usuário |
| `POST /auth/alterar-senha` | revoga todas e **devolve 200 com um par novo** (antes era 204) |
| `POST /usuarios/{id}/redefinir-senha`, `/desativar`, `PATCH` com mudança de `papel` | revoga todas as do alvo |

`/auth/refresh` e `/auth/logout` têm limite por IP (`REFRESH_RATE_LIMIT_MAX` / `_JANELA_S`, padrão
30/min). O access token não é revogado individualmente: vale até 15 min e `ativo`/`papel` são lidos
do banco a cada requisição.

**Nota de release:** os refresh emitidos antes da Fase 6 não existem na tabela e deixam de valer;
**todos os usuários relogam uma vez**.

## Worker de manutenção

`python -m app.worker` (mesma imagem da API) roda, a cada `MANUTENCAO_INTERVALO_MIN` (60, com lock
no Redis para dois workers não rodarem juntos), a limpeza de `refresh_tokens` vencidos há mais de 1
dia e de dispositivos pareados vencidos há mais de 30. `SIGTERM` termina o passo em curso (até
`WORKER_SHUTDOWN_S`) e sai. `WORKER_EMBUTIDO=true` roda o loop dentro da API (só para
desenvolvimento).

> **Bot do WhatsApp removido.** O bot (webhook, fila, Gemini e conexão por QR code Evolution) saiu
> do sistema. A migration `0014` **apaga** as tabelas `whatsapp_mensagens` e `conversas_whatsapp`;
> as comandas que ele abriu continuam (`origem = whatsapp`, `aberta_por_id` nulo). Variáveis
> `BOT_*`, `WHATSAPP_*`, `GEMINI_*` e `EVOLUTION_*` do `.env` não são mais lidas e podem ser apagadas.

## Avisos no celular por QR code

O PC do balcão gera um QR; o celular lê, vira um **dispositivo pareado** e passa a receber os avisos
do sistema e a ver as comandas abertas, mesmo longe do balcão. **Hoje nenhuma funcionalidade publica
avisos** (o bot era a única fonte): o pareamento, o SSE e o Web Push seguem prontos para a próxima. O back não gera a imagem do QR: o front monta `<origem do front>/parear?c=<codigo>`.

| Quem | Rota | Para quê |
|---|---|---|
| Balcão (login) | `POST /dispositivos/pareamento` | gera o código do QR (uso único, 2 min) |
| Celular (sem login) | `POST /dispositivos/pareamento/confirmar` `{codigo, nome?}` | troca o código pelo `token` (devolvido uma vez) |
| Balcão (login) | `GET /dispositivos`, `DELETE /dispositivos/{id}` | lista e revoga celulares |
| Celular (`Bearer <token>`) | `GET /dispositivos/eu` | valida o token (401 = revogado: peça novo QR) |
| Celular | `GET /dispositivos/eu/eventos` | o mesmo SSE de `/eventos/pedidos` |
| Celular | `GET /dispositivos/eu/comandas-abertas?origem=` | comandas abertas (`origem` opcional); só leitura |
| Celular | `GET /dispositivos/eu/push/chave`, `PUT`/`DELETE /dispositivos/eu/push` | Web Push (abaixo) |

Segurança: o código e o token têm 256 bits e só o hash vai ao banco; o código é queimado numa única
instrução SQL (sem corrida). O token do celular **só** abre as rotas `/dispositivos/eu/*`: não vale
em `/comandas`, `/caixa` etc. (e o JWT do operador não vale como token de celular). O celular age
com a permissão de quem gerou o QR: se esse usuário for desativado ou perder o papel operacional, o
celular cai (401). Revogar é imediato nas chamadas novas; um stream SSE já aberto só termina quando
reconecta. Pareamentos nunca confirmados e dispositivos revogados são apagados pela manutenção.

**Web Push (tela bloqueada).** O SSE só funciona com o app aberto no celular. Para avisar com a tela
bloqueada, configure as chaves VAPID (`python -m scripts.gerar_vapid` e as variáveis
`VAPID_PRIVATE_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_SUBJECT` no `.env`). Sem elas
`GET /dispositivos/eu/push/chave` devolve `chave_publica: null` e o front usa só o SSE. O front
registra um service worker, faz `pushManager.subscribe({ applicationServerKey: chave_publica })` e
envia o `PushSubscription.toJSON()` em `PUT /dispositivos/eu/push`. O payload do push é
`{tipo, titulo, corpo}`, sem telefone nem texto do cliente (título e corpo vêm dos dados do aviso). Requer HTTPS (o Caddy da Fase 6 já
cobre) e, no iPhone, o app instalado na tela inicial (PWA).

## Produção (Fase 6)

Runbook completo em [`docs/operacao.md`](docs/operacao.md). Resumo:

- **Imagem**: multi-stage, instala do `uv.lock`, usuário não-root, `GIT_SHA`/`APP_VERSION` em
  `/health`. Três comandos: **api** (`python -m app.serve`, 1 worker uvicorn por container; escala por
  réplica), **worker** (`python -m app.worker`) e **migrate** (`alembic upgrade head`, roda uma vez,
  **fora** do start da API). Migrations só aditivas (expand/contract).
- **Compose**: `deploy/docker-compose.prod.yml` (banco e Redis sem porta publicada e sem senha
  padrão, healthchecks, limites, log com rotação, `migrate` antes de `api`/`worker`, Redis com
  senha e `appendonly`) e `deploy/Caddyfile` (HTTPS automático, limite de body, SSE sem buffer,
  `/metrics` bloqueado para fora).
- **Redis** (`REDIS_URL`, obrigatório em produção; chaves `acai:<ambiente>:` sem dado pessoal em
  claro): rate limit de login/refresh e avisos do SSE (Pub/Sub). Com o
  Redis fora do ar: o login degrada para memória local (log `ERROR`); SSE só na mesma réplica;
  `/ready` dá 503.
- **Logs**: JSON, um por linha, com `request_id` (`X-Request-ID` aceito só se casar
  `^[A-Za-z0-9._-]{8,64}$`), `usuario_id`, rota por **template** e **nunca** query string, token,
  senha, e-mail, número ou texto de mensagem (filtro de redação). Exceção não tratada devolve
  `500 {"code":"erro_interno","request_id":...}` sem stacktrace (o traceback fica no log).
- **Saúde e métricas**: `GET /health` (liveness) e `GET /ready` (banco, Redis e `alembic_version` no
  head; 503 com booleanos, sem detalhe). `GET /metrics` (Prometheus, Bearer `METRICS_TOKEN`):
  `http_requests_total`, `http_request_duration_seconds`,
  `login_falhas_total`, `refresh_reuso_total`, `sse_inscritos`, `redis_falhas_total`.
- **Borda**: `TRUSTED_PROXIES` (uvicorn `--proxy-headers`; `*` recusado), `ALLOWED_HOSTS`, CORS sem `*`
  nem localhost, limite de body **em stream** em todas as rotas (413), `Content-Security-Policy`,
  `Permissions-Policy`, `Cache-Control: no-store` em `/auth/*`, pool do banco e `statement_timeout`.
  Em produção a API **não sobe** sem `REDIS_URL`, `ALLOWED_HOSTS`, `METRICS_TOKEN`, CORS válido,
  `TRUSTED_PROXIES` sem `*` e `SECRET_KEY` real.
- **Backup**: `deploy/backup.sh` (`pg_dump -Fc`, criptografado com `age` antes de sair, 7 diários + 4
  semanais em bucket S3-compatível) e `deploy/restore.sh`; o CI testa dump → restore → `alembic check`.
- **CI/CD**: `ci.yml` (PostgreSQL + Redis, `pytest` com os marcadores `postgres` e `redis`, downgrade
  `0014 → 0012 → head` e `→ 0009 → head`, backup/restore, build da imagem, `trivy`, validação do compose e do
  Caddyfile) e `deploy.yml` (manual ou tag `v*`, GHCR, SSH, `migrate`, espera `/ready`, *smoke test*,
  **rollback automático** se o `/ready` não ficar verde; segredos no Environment `production`).

## Próximos passos
1. Múltiplos caixas/terminais simultâneos
2. Estorno, reabertura e cancelamento de comanda fechada (exigem devolver estoque e pagamento)

# Briefing do front: Açaí Família (para o Claude Design)

Sistema de gestão de uma açaiteria. O back é uma API REST em FastAPI (JSON, datas ISO 8601, dinheiro
como string decimal com 2 casas). Docs interativas em `/docs` (só fora de produção). O PC fica no
balcão; o celular do responsável recebe avisos de pedidos quando ele sai.

Adapte as telas às funcionalidades abaixo. Onde uma tela pedir algo que a API não oferece, diga
em vez de inventar.

## Convenções da API

- **Autenticação:** `Authorization: Bearer <access_token>`. Access dura 15 min; refresh dura 7 dias e
  **gira a cada uso** (guarde o novo par; reusar um refresh antigo derruba a sessão inteira).
- **Papéis:** `admin`, `gerente`, `atendente`, `caixa`. A UI deve esconder o que o papel não pode.
- **Erros:** `{ "code": "...", "detail": "..." }`. Use o `code` para reagir (ex.: `comanda_nao_aberta`,
  `muitas_tentativas` com `Retry-After`, `token_invalido`).
- **Listas:** paginadas com `limit`/`offset` e resposta `{ itens, total, limit, offset }`.
- **Tempo real:** SSE (`text/event-stream`) com `fetch` + stream (o header Bearer não funciona
  com `EventSource`). Hoje nenhuma funcionalidade publica eventos (o bot do
  WhatsApp, a única fonte, foi removido). É só um aviso: depois recarregue pela lista.

## Módulos e telas sugeridas

### 1. Login e sessão
`POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `POST /auth/logout-todos`,
`GET /auth/me`, `POST /auth/alterar-senha` (devolve novo par de tokens).
Tela de login com bloqueio por excesso de tentativas (429), troca de senha, "sair de todos os
dispositivos".

### 2. Usuários (admin/gerente)
`POST/GET /usuarios`, `GET/PATCH /usuarios/{id}`, `.../desativar`, `.../reativar`,
`.../redefinir-senha`. Criar e alterar papel: só admin. Sempre deve existir um admin ativo; ninguém
desativa nem rebaixa a si mesmo.

### 3. Cardápio (leitura: todos; escrita: admin/gerente)
Categorias, tamanhos, adicionais e produtos, todos com criar, listar, atualizar, ativar e desativar
(`/categorias`, `/tamanhos`, `/adicionais`, `/produtos`). Preço por produto e tamanho:
`PUT /produtos/{id}/tamanhos/{tamanho_id}`. Item inativo some do atendimento mas o histórico fica.

**Venda por peso** (açaí, creme, sorvete): produto com `vendido_por_peso: true` (em `POST/PATCH
/produtos`) tem preço por **kg**, cadastrado num tamanho "Kg" (`PUT /produtos/{id}/tamanhos/{tamanho_id}`),
e a ficha técnica dele é **por kg**. Ao lançar o item, mande `peso_kg` (3 casas, até 99,999) lido da
balança; a quantidade é sempre 1. O subtotal é `preço do kg × peso` arredondado em centavos (meio para
cima). `PATCH .../itens/{id}` aceita `peso_kg` para repesar. O item devolve `peso_kg` (nulo nos
produtos unitários) e `preco_unitario` continua sendo o preço do kg congelado. Fechar a comanda baixa
o estoque pelo peso (ficha × kg). Erros: `peso_obrigatorio`, `produto_nao_vendido_por_peso`,
`quantidade_invalida_para_peso`, `item_nao_vendido_por_peso`, `peso_invalido`.

### 4. Estoque (admin/gerente)
Insumos (`/estoque/insumos`), movimentações de entrada, saída e ajuste
(`POST/GET /estoque/insumos/{id}/movimentacoes`), alertas de estoque baixo (`GET /estoque/alertas`).
Ficha técnica (receita) por produto e tamanho e por adicional
(`/produtos/{id}/tamanhos/{tamanho_id}/ficha-tecnica`, `/adicionais/{id}/ficha-tecnica`): fechar
a comanda baixa o estoque sozinho.

### 5. Comandas (admin/gerente/atendente/caixa)
`POST /comandas` (origem `balcao` ou `whatsapp`), `GET /comandas` (filtros: status, origem, cliente,
aberta_por_id, de, ate), `GET /comandas/{id}`, itens (`POST/PATCH/DELETE .../itens`). O preço do item
é congelado no lançamento. Item com tamanho, adicionais e observação.
**Fechar** (`POST .../fechar`, admin/gerente/caixa) recebe os pagamentos e pode falhar por estoque
insuficiente ou caixa fechado. **Cancelar** (`POST .../cancelar`) pede motivo. O atendente lança,
mas não fecha.

### 6. Caixa (admin/gerente/caixa)
Abrir sessão com troco inicial, sangria e suprimento (`POST .../movimentos`), fechar com conferência
do valor contado (mostra diferença), sessão atual, histórico (`/caixa/sessoes`). Formas de
pagamento: `dinheiro`, `pix`, `cartao_debito`, `cartao_credito`. Sem caixa aberto não fecha comanda.

### 7. Financeiro (admin/gerente)
Categorias e lançamentos de contas a pagar e a receber (`/financeiro/categorias`,
`/financeiro/lancamentos`), com baixar (pagar/receber) e cancelar.

### 8. Dashboard (admin/gerente)
`/dashboard/visao-geral`, `/vendas/resumo`, `/vendas/serie`, `/vendas/mais-vendidos`,
`/vendas/por-forma-pagamento`, `/vendas/por-hora`, `/estoque/critico`, `/financeiro/fluxo-caixa`,
`/financeiro/contas`. Aceitam período (de/ate) e devolvem dados prontos para gráfico.

### 9. Bot do WhatsApp (removido)
O bot saiu do sistema: as rotas `/bot/*` e `/webhooks/whatsapp*` não existem mais. Remova do front a
tela do bot, a conexão por QR do WhatsApp e o tratamento dos avisos `pedido_whatsapp`, `humano` e
`falha_*`. Comandas antigas com `origem = whatsapp` continuam na listagem. O SSE
`GET /eventos/pedidos` segue de pé, mas hoje nada publica nele.

### 10. Celular pareado por QR
**No PC (aba "Celulares"):** `POST /dispositivos/pareamento` devolve `{codigo, expira_em}` (uso único,
2 min). Desenhe o QR com `<origem do front>/parear?c=<codigo>`, com contagem regressiva e botão
"gerar novo". Liste os celulares (`GET /dispositivos`: nome, pareado em, último uso, push ativo) e
revogue (`DELETE /dispositivos/{id}`).

**No celular (PWA, sem login):** a página `/parear` lê `c`, pede um nome opcional e chama
`POST /dispositivos/pareamento/confirmar` `{codigo, nome?}`, que devolve `token`. Guarde o token (ele
só aparece uma vez) e use `Authorization: Bearer <token>` em:
`GET /dispositivos/eu` (validar; 401 = revogado, volte para "ler novo QR"),
`GET /dispositivos/eu/comandas-abertas` (comandas abertas, só leitura; `?origem=` filtra),
`GET /dispositivos/eu/eventos` (SSE em tempo real).
**Push com a tela bloqueada:** `GET /dispositivos/eu/push/chave` (`chave_publica` nula = sem push,
use só SSE), registre o service worker, `pushManager.subscribe` e envie o resultado em
`PUT /dispositivos/eu/push` (`DELETE` para desligar). O push chega como `{tipo, titulo, corpo}`.
Requer HTTPS; no iPhone, o app precisa estar instalado na tela inicial. O token do celular só
vale nessas rotas `/dispositivos/eu/*`.

### 11. Operação
`GET /health` (vivo) e `GET /ready` (banco e Redis; 503 quando fora).

## Pedidos de adaptação ao design

1. Layout de balcão (PC) para atendimento rápido e layout de celular (PWA) para acompanhar pedidos.
2. Tratar nos fluxos os erros de negócio acima (estoque insuficiente, caixa fechado, comanda não
   aberta, rate limit) com mensagens claras.
3. Esconder menus por papel; o celular só mostra pedidos abertos e avisos.
4. Estados vazios, de carregamento e de reconexão do SSE (mostrar "reconectando" e recarregar a
   lista ao voltar).

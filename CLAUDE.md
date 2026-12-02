# Coding Standards — Priortec / Network2Express

## Role
You are an assistant for Automation + AI application development at Priortec.
This project is **Network2Express**: bot Python que varre pastas de rede do servidor fiscal
da Accountacy Contabilidade, identifica PDFs de obrigações fiscais pelo prefixo do nome,
e os copia (mantendo o nome original) para a **Pasta Express** configurada — sem navegador, sem Selenium.

## Language conventions
- **Code identifiers** (variables, methods, properties, interfaces, type literals) must be in **English**.
- **User-facing strings**, log messages, comments, and `print` output must be in **Portuguese**.

## Casing
- Python: `snake_case` for all identifiers.

## Classes and abstraction
- Create classes and abstractions only when genuinely necessary — not speculatively.
- Prefer flat functions and simple modules for single-responsibility logic.

## Error handling
- Always add proper exception handling so that automated processes fail loudly, not silently.
- Surface errors in Portuguese with enough context to diagnose.

## Comments
- Write comments only when the *why* is non-obvious. Never describe what well-named code already says.

---

## This project (Bindi - Vibra)

### O que é
Bot Python (Selenium) que confere no **Canal de Negócios Vibra** se os pedidos da BindiLog estão
**autorizados**. Integração com o **Portal Bindi Log** (`C:\Priortec\Bindi-PAINEL`): busca os itens
pendentes em `GET /api/rpa/vibra/pendentes` (pedido, nº na Vibra, unidade com **CNPJ** `stationTaxId`
e nome na distribuidora `stationDistributorName`, produto, quantidade solicitada, `distributorStatus` e
`authorizedQtyM3` atuais) e reporta em `POST /api/rpa/vibra/situacao`
(`{items: [{distributorOrderNumber, productName, quantityLiters, approved, invoiced, notAuthorized?}]}`; o portal grava
`order_item.distributor_status = 'autorizado'` + `authorized_qty_m3` (ou `'nao_autorizado'`, ver abaixo); resposta `{updated, notFound, failed}`).

**Onde confere (desde 25/11/2026):** a tela "Pedidos > Consultar" ("Meus pedidos") não mostra todos os
postos, então a conferência é na **Lista de Remessas** da tela **Programação FOB > Cadastrar** (a mesma
do projeto `C:\Priortec\Bindi - Cadastro`), que lista, por **Pool** (posto), as remessas já autorizadas:
login único com `VIBRA_USUARIO`/`VIBRA_SENHA` (login de cadastro) > home > unidade `VIBRA_UNIDADE`
(padrão `10076 - POSTO ZEPPE SAO JOSE LTDA`) > Programação > Programação FOB > Cadastrar > Pesquisar >
Compartimentação > para cada posto com itens pendentes, seleciona o Pool e lê a Lista de Remessas
(`ProcessModule`):
- **Pool do posto**: pelo CNPJ (a opção começa com ele: "17272550000162 - POSTO ZEPPE SAO JOSE LTDA
  (P. SAO JOSE)"); sem CNPJ igual, pelo nome - que **não** é igual ao do portal - comparando as palavras
  significativas (sem acento, sem POSTO/LTDA/COMERCIO..., `MIN_NAME_SCORE` 60%); sem casar, procura os
  pedidos em **todos** os Pools (cada lista é lida uma vez por execução).
- **Item autorizado** = linha com Ordem = nº do pedido na Vibra (sem zeros à esquerda) e produto do
  portal contido no da Vibra ("Etanol Hidratado" ⊆ "ETANOL HIDRATADO COMBUSTIVEL"; remessa única do
  pedido vale mesmo com nome diferente). Volume = **soma** das linhas (a Vibra divide a remessa: 10 + 5
  m³); menor que o solicitado = autorizado parcial; maior ou igual = autorizado total (o bot envia o
  volume da Vibra e o portal limita `authorized_qty_m3` ao solicitado).
- **Não aparece** = ainda não autorizado: **nada é reportado** (o item continua como está no portal),
  **exceto** se outro item do mesmo pedido estiver autorizado (na lista agora ou já `autorizado` no portal):
  aí vai `approved: false, notAuthorized: true` e o portal grava `distributor_status = 'nao_autorizado'`
  (sem volume autorizado), com o símbolo ⊗ laranja na fila, no compartimento e no cartão do pedido
  ("só os outros itens deste pedido foram autorizados"). Item já `autorizado` não é rebaixado (fora da
  lista = remessa já programada). Linha do pedido na lista sem item correspondente (nome de produto
  diferente) impede a marcação (`[AVISO]`). Se o item aparecer depois, vira `autorizado` normalmente.
- Item já `autorizado` cujo volume na lista caiu (parte já programada numa viagem) **não** é reduzido.
- **Não detecta mais** "bloqueado" nem "Totalmente Faturado" (só existiam na tela antiga, por pedido).
As funções da tela antiga (`open_orders_list`, `extract_order_items`...) continuam em `VibraPortal.py`,
sem uso. O login por unidade (`GET /api/rpa/vibra/unidades/{id}/login`) também deixou de ser usado.
A lista coletada vai para `pedidos_vibra.csv`. 2FA pela Vibra Token API (`C:\Priortec\Bindi-Email`),
igual ao Bindi - Cadastro; sem ela, não há token de unidade para cair (o login não é de uma unidade).
Perfil do Chrome `chrome_profile/lista_remessas` e cookies `vibra_cookies_remessas.json`.

### Navegação no portal (seletores confirmados via DOM)
```
Login (SSO)        #username, #password, #loginBt
Home               cn.vibraenergia.com.br/home/#/
Popup Informativos app-informativo-lateral i.md-icons 'close' (fechar antes de usar o menu)
Menu lateral       antigo app-menu-item div.main-item span.titulo (hover) / "NOVA HOME"
                   home-acesso-rapido-lateral (mat-icon.icone-expandir);
                   Programação > Programação FOB > Cadastrar
Unidade ativa      div.dados-cliente span.nome; troca: i.trigger-grupo-empresa > div.grupo-empresa
                   (div.razao-social span + input[type=radio]) > 'Trocar'
Pesquisa Remessas  #forumlarioPesquisa:comboBase; input[type=submit][value=Pesquisar] (o visível)
Compartimentação   #comboPool (select2: selecionar via jQuery .val().trigger('change') e esperar
                   jQuery.active/jsf.ajax); Lista de Remessas tr#tblRemessas:N:row (só as visíveis -
                   há cópia para celular): Ação, Produto, Data Limite, Volume (m³ "5,000"), Ordem, Detalhes
```

### Stack
Python 3.11+, `selenium`, `python-dotenv`, `requests`. `PEDIDOS_PATH` (opcional) é um CSV com a coluna
`pedido` e `unidade_id` (id da unidade no portal) para restringir a execução a pedidos específicos.

### Estrutura de pastas do projeto
```
├── main.py                          ← orquestrador (INIT → GET_DATA → PROCESS → END)
├── Framework/
│   ├── InitModule.py                ← valida .env, credenciais e pré-requisitos
│   ├── GetDataModule.py             ← pedidos pendentes do Portal Bindi Log (ou PEDIDOS_PATH)
│   ├── ProcessModule.py             ← login → Programação FOB > Cadastrar → Pool de cada posto → Lista de Remessas → reporta
│   ├── EndModule.py                 ← finalização (fecha o CSV, imprime resumo)
│   └── RPAFrameworkException.py     ← exceção controlada
├── Automation/
│   └── VibraPortal.py               ← passos Selenium do portal Vibra
├── Utils/
│   ├── DriverFactory.py             ← cria o Chrome WebDriver + persiste cookies do SSO
│   ├── PortalClient.py              ← cliente HTTP do Portal Bindi Log (pendências e situação)
│   └── TokenApiClient.py            ← cliente da Vibra Token API (código 2FA lido do Gmail)
├── Log/
│   └── LogModule.py                 ← grava a conferência em pedidos_vibra.csv
├── requirements.txt
├── .env                              ← não versionar
└── .env.example
```

---

## FrameworkRE — como funciona

Padrão **FrameworkRE** adaptado para Python pela Priortec. Pipeline linear de 4 módulos.
**Reutilize este padrão em todos os projetos de automação Priortec.**

### Pipeline: INIT → GET_DATA → PROCESS → END

```
main.py
  └── InitModule.initialize()        # 1. Valida ambiente (falha total se erro)
  └── GetDataModule.get_data()       # 2. Carrega itens; None = processar tudo
  └── ProcessModule.process_items()  # 3. try/except isolado por item
  └── EndModule.finalize()           # 4. sempre executa (finally)
```

### Módulos e responsabilidades

**InitModule** — valida variáveis de ambiente obrigatórias, existência de paths e pré-requisitos.
Levanta `RPAFrameworkException` para falhas que impedem qualquer execução. Nunca abre browser ou
lê dados de negócio aqui.

**GetDataModule** — única responsabilidade: ler a fonte de dados e devolver `list[dict]` ou `None`.
Filtra itens já processados. Nunca escreve.

**ProcessModule** — itera sobre os itens; cada item tem seu próprio `try/except` (erro em um item
não para o loop). Chama `LogModule` para persistir STATUS e RESULTADO. Instancia scanners/copiers
dentro do loop para evitar estado compartilhado.

**EndModule** — executado no `finally` de `Main.run()`. Fecha recursos, imprime resumo.

**RPAFrameworkException** — para erros controlados (configuração errada, pré-requisito faltando).
Esses erros terminam o processo inteiro. Erros de negócio por item usam `Exception` comum.

**LogModule** — único módulo que escreve na planilha (`openpyxl`). Mantém workbook aberto durante
toda a execução. `write_value(row_index, column_name, value)`. Fecha no `EndModule`.

### Regras do FrameworkRE
1. Um módulo, uma responsabilidade.
2. Falha ruidosa: todo `except` loga com contexto antes de relançar ou registrar.
3. Estado isolado por item: instanciar recursos dentro do loop.
4. LogModule é o único que escreve na planilha.
5. Erros em um item não param o pipeline — registram e continuam.

---

## Estilo CLI
- Separadores `"=" * 55` entre clientes.
- Prefixos: `[OK]`, `[INFO]`, `[AVISO]`, `[ERRO]`, `[ERRO Framework]`.
- Não usar `logging` do Python — `print` direto conforme padrão Priortec.

## Deploy
Railway, via `Dockerfile` (Python 3.11-slim + Google Chrome) + `railway.json`
(`restartPolicyType: "ON_FAILURE"`, **sem Cron Schedule**, nem no dashboard). Variáveis de ambiente no
dashboard do Railway (nunca no Dockerfile): `PORTAL_API_URL`, `PORTAL_API_TOKEN`,
`VIBRA_TOKEN_API_URL`, `VIBRA_TOKEN_API_TOKEN`, `VIBRA_USUARIO`, `VIBRA_SENHA` (login de cadastro,
o mesmo do Bindi - Cadastro) e, opcional, `VIBRA_UNIDADE`. `CHROME_HEADLESS=1`
já vem fixo no Dockerfile (a Akamai da Vibra dá "Access Denied" para `HeadlessChrome` no
User-Agent; o `DriverFactory` troca por `Chrome` em headless).

Serviço contínuo: `main.py` repete o pipeline a cada `SCHEDULE_INTERVAL_MINUTES` (padrão 5; 0 = uma vez) e,
entre os ciclos, consulta `POST /api/rpa/execucao` a cada `RUN_REQUEST_POLL_SECONDS` (padrão 1): o botão
"Executar agora" do portal grava `agent_heartbeat.run_requested_at` e a consulta lê e limpa o campo.
`RUN_REQUEST_TIMEOUT_SECONDS` (10) e `RUN_REQUEST_ERROR_WAIT_SECONDS` (30) valem para o portal fora do ar.
Perfil/cookies persistem entre ciclos, mas não entre deploys (sem volume): cada deploy pede um código 2FA novo.

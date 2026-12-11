# Inspeção de Rodantes – Clealco (PWA offline-first)

Aplicativo web instalável para lançar no campo, **sem sinal**, as inspeções do material rodante ITM das colhedoras John Deere **CH570** e **CH950** (unidades Clementina e Queiroz). Quando há internet, as inspeções vão para uma base central; de lá o `sincronizar.py` alimenta o agente (`rodantes_agente.py`) e o dashboard.

```
 Celular (PWA, IndexedDB) ──internet──▶ Backend central ◀── sincronizar.py ──▶ rodantes_agente.py ──▶ dash/*.json
   ficha + % ITM ao vivo                 Apps Script + Planilha     (agendado)       exportar_dashboard.py
   fila de envio                         ou API Python (SQLite)
```

## Custo zero (configuração recomendada)

| Parte | Serviço gratuito | Limite que importa |
|---|---|---|
| Código | GitHub, repositório **privado** | — |
| App (PWA) | **Cloudflare Pages** (ou Netlify) ligado ao repositório privado | Cloudflare: banda ilimitada, 500 publicações/mês. Netlify: 100 GB/mês. |
| Servidor central | **Google Planilha + Apps Script** com uma conta Google | Conta comum: 30 execuções simultâneas, 6 min por execução, 10 milhões de células por planilha (décadas de inspeções). |
| Agente e sincronização | O PC que já tem o laudo: Python + Agendador de Tarefas do Windows | — |

A API Python (opção 2 da seção 3) também é gratuita, mas exige um servidor ligado com HTTPS; para custo e trabalho zero, use o Apps Script. O GitHub Pages só é gratuito com repositório **público**; como o repositório tem o agente da Clealco, prefira Cloudflare Pages ou Netlify, que publicam a partir de repositório privado sem custo. O app publicado não contém dados nem segredos: as inspeções ficam no celular e na planilha.

Use uma conta Google **da empresa ou criada só para isso** (ex.: `rodantes.clealco@gmail.com`), não a pessoal de alguém, para a planilha não depender de uma pessoa.

> O `app/itm.js` já traz as **tabelas ITM oficiais** de `tabelas_itm.py` (CH570/CH670 jul/2014 e CH950 Rev.1 2020) e os limites `LIMITE_GIRO`/`LIMITE_DESTRUICAO`. Se o `tabelas_itm.py` mudar, gere de novo (seção 2).

---

## 1. Conteúdo da pasta

| Caminho | O que é |
|---|---|
| `rodantes_agente.py`, `exportar_dashboard.py`, `tabelas_itm.py` | O agente da Clealco (planejamento, auditoria, dashboard) e as tabelas ITM oficiais. |
| `app/` | O PWA (HTML + CSS + JS puro, sem build). É só esta pasta que vai para o servidor web. |
| `app/itm.js` | Tabelas ITM e cálculo do % de desgaste/índice (gerado a partir do `tabelas_itm.py`). |
| `app/sw.js` | Service worker: precache, cache-first, limpeza de caches antigos, Background Sync. |
| `server/apps_script/` | Backend opção 1: Google Apps Script + Google Planilha. |
| `server/api/app.py` | Backend opção 2: API FastAPI + SQLite para hospedar internamente. |
| `server/exemplo_frotas.json` | Cadastro de frotas **fictício**, só para teste. |
| `sincronizar.py` + `config.ini.exemplo` | Atualização do dashboard (agendável). |
| `tools/gerar_itm_js.py` | Copia as tabelas de `tabelas_itm.py` para `app/itm.js`. |
| `tools/gerar_icones.py` | Gera os ícones PNG (fundo amarelo, letra R). |
| `tools/gerar_hash_pin.py` | Gera sal + hash de PIN (alternativa ao menu Rodantes → Cadastrar ADMIN). |
| `tests/` | Testes (Node, pytest, Playwright). |

O agente fica na raiz do projeto (`[agente] pasta = .` no `config.ini`); a `base_inspecoes_app.json` é criada e mantida ali pelo `mesclar-base`. Se o agente rodar em outra pasta, aponte `[agente] pasta` para ela.

---

## 2. Tabelas ITM

O `app/itm.js` é gerado a partir do `tabelas_itm.py` (formato `TABELAS[modelo][COMPONENTE] = (descrição, instrumento, [11 medidas de 0% a 100%])`, com `ELO`, `BUCHA`, `PASSO`, `ROLETE_INF`, `ROLETE_SUP`, `MOTRIZ`, `RODA_GUIA`) e copia também `LIMITE_GIRO` e `LIMITE_DESTRUICAO`. Se as tabelas mudarem:

```bash
python tools/gerar_itm_js.py
```

Depois **suba a versão** em `app/sw.js` (`VERSAO`) e em `app/app.js` (`VERSAO_APP`) para os aparelhos baixarem a nova tabela, e rode o teste que compara o JS com `tabelas_itm.pct_desgaste` (pontos da tabela, meios de faixa, abaixo do novo, extrapolação e saturação em 150%, nos dois modelos) e confere os limites:

```bash
npm test
```

Regras (as mesmas do agente): interpolação linear entre os pontos de 10 em 10%, extrapolação pela última faixa até 150%, medida em branco não vira desgaste, medida "mais nova" que o 0% dá 0%. A roda guia é medida em profundidade (cresce com o desgaste) e o CH950 não tem tabela de passo. O índice da fase usa o % da **média das medidas** LE/LD, como o `cenario_e_planejamento` do agente. Selo: verde < 70%, amarelo 70–99%, vermelho ≥ 100%.

---

## 3. Escolher e configurar o backend

Os dois backends têm o mesmo contrato e as mesmas regras: token do aparelho, só inspetor autorizado e ativo grava inspeção, só ADMIN grava cancelamento e inspetor, upsert por `id` (reenviar não duplica), inspeção nunca é apagada nem alterada.

### Opção 1 – Google Apps Script + Google Planilha

1. Crie uma Planilha Google vazia → **Extensões → Apps Script**.
2. No `Código.gs`, apague o conteúdo e cole `server/apps_script/Code.gs`. (Opcional: em **Configurações do projeto ⚙** marque "Mostrar arquivo de manifesto 'appsscript.json' no editor" e cole `server/apps_script/appsscript.json`; ou só escolha o fuso **São Paulo** ali.) Salve (Ctrl+S).
3. Volte à planilha e **recarregue a página (F5)**. Aparece o menu **Rodantes**:
   - **1. Preparar planilha** – cria as abas `inspecoes`, `cancelamentos`, `inspetores`, `frotas`. Na primeira vez o Google pede autorização: *Revisar permissões* → sua conta → *Avançado* → *Acessar (não seguro)* → *Permitir* (é o seu próprio script). Depois clique no item de novo.
   - **2. Gerar tokens** – grava `TOKENS_APARELHO` e `TOKEN_AGENTE` nas Propriedades do script e mostra os dois. Guarde-os em local seguro. Se rodar de novo, pede confirmação, porque trocar os tokens desliga os celulares e o agente.
   - **3. Cadastrar ADMIN** – pergunta matrícula, nome e PIN (duas vezes). Na aba `inspetores` ficam só o sal e o hash; o PIN não é gravado.
   - **Mostrar tokens** – mostra de novo os tokens.
   (Sem o menu: crie as propriedades à mão em **Configurações do projeto → Propriedades do script** e use `python tools/gerar_hash_pin.py` para o ADMIN.)
4. Cadastre as frotas (aba `frotas`) ou deixe o `sincronizar.py` publicar a partir do Planejamento.
5. No editor: **Implantar → Nova implantação** → engrenagem *Selecionar tipo* → **App da Web**; *Executar como*: **Eu**; *Quem pode acessar*: **Qualquer pessoa** → **Implantar**. Copie a **URL do app da Web** (`https://script.google.com/macros/s/.../exec`).
6. Teste no navegador: `<URL>?op=cadastro&token=<TOKEN DOS CELULARES>` deve mostrar `{"ok":true,...}` com o seu ADMIN; sem token, `{"ok":false,"erro":"Token inválido."...}`.

Os aparelhos usam *Tipo de servidor = Google Apps Script*, a URL `/exec` e um token de `TOKENS_APARELHO`. A cada mudança no `Code.gs`, faça **Gerenciar implantações → editar → Nova versão** (a URL continua a mesma).

### Opção 2 – API interna em Python (FastAPI + SQLite)

```bash
pip install -r requirements.txt
```

Configure por variáveis de ambiente (nunca no código):

| Variável | Para quê |
|---|---|
| `RODANTES_DB` | Caminho do SQLite (padrão `server/api/rodantes.db`) |
| `RODANTES_TOKENS_APARELHO` | Tokens dos aparelhos, separados por vírgula |
| `RODANTES_TOKEN_AGENTE` | Token do `sincronizar.py` |
| `RODANTES_CORS` | Origem do PWA, ex. `https://rodantes.clealco.local` (padrão `*`) |
| `RODANTES_APP_DIR` | (opcional) pasta `app/` para a própria API servir o PWA em `/app/` |

```bash
python server/api/app.py criar-admin --matricula 0000 --nome "Nome do Responsável"   # pede o PIN
python server/api/app.py importar-frotas server/exemplo_frotas.json                  # só para teste
python server/api/app.py servir --host 0.0.0.0 --port 8000
```

Coloque atrás de HTTPS (IIS com ARR/URL Rewrite, nginx ou Caddy). Endpoints: `GET /api/cadastro`, `POST /api/inspecoes`, `POST /api/cancelamentos`, `POST /api/status`, `POST /api/inspetores`, `GET /api/inspecoes` (ADMIN), e para o agente `GET /api/exportar`, `POST /api/marcar`, `POST /api/frotas`. Token em `Authorization: Bearer <token>`. Saúde: `GET /api/saude`.

No aparelho: *Tipo de servidor = API interna (Python)*, URL base (ex. `https://servidor/rodantes`), token de aparelho.

---

## 4. Hospedar o PWA

Publique o conteúdo de `app/` em qualquer servidor **HTTPS** estático (service worker exige HTTPS; `localhost` também serve para teste).

- **Cloudflare Pages ligado ao GitHub (gratuito, é o que está em uso):** projeto `rodantes` → `https://rodantes.pages.dev`.
  1. Cloudflare → *Workers & Pages* → *Create* → aba **Pages** → *Connect to Git* → repositório `rodantes`.
  2. *Framework preset* = None · *Build command* **vazio** · *Build output directory* **vazio** · *Root directory (advanced)* = **`app`**. Com a raiz em `app/`, o Cloudflare não tenta instalar as dependências Python/Node do repositório (sem isso a publicação falha).
  3. Cada `git push` na `main` publica sozinho em ~1 min. Para conferir a versão no ar, abra `https://rodantes.pages.dev/sw.js` e veja `VERSAO`.
  4. O arquivo `app/_headers` impede o cache do `sw.js`. O workflow `.github/workflows/publicar-app.yml` só roda os testes; não publica nem precisa de token do Cloudflare.
- **Netlify (gratuito):** *Add new site* → *Import from Git* → repositório `rodantes`; o `netlify.toml` já diz para publicar `app/` sem build.
- **GitHub Pages:** gratuito só com repositório público (suba `app/` num repositório separado, público, se quiser usar).
- **IIS interno:** copie `app/` para um site com certificado; adicione o tipo MIME `.webmanifest` → `application/manifest+json`. Não cacheie `sw.js` (cabeçalho `Cache-Control: no-cache` para esse arquivo).
- **Teste local:** `npm run servir` e abra `http://localhost:8080`.

Para publicar uma nova versão: altere os arquivos, suba `VERSAO` em `sw.js` e `VERSAO_APP` em `app.js`. Os aparelhos baixam a versão nova na próxima abertura com internet e apagam o cache antigo.

---

## 5. Primeiro uso no aparelho e cadastro de inspetores

1. Abra o endereço do PWA com internet. Na **Configuração inicial**, escolha o tipo de servidor, a URL e o token do aparelho → **Baixar cadastro**.
2. Entre com matrícula + PIN do ADMIN.
3. **Administração → Inspetores:** cadastre cada inspetor (matrícula, nome, perfil INSPETOR ou ADMIN, PIN de 4 a 6 dígitos). O PIN nunca sai do aparelho: só o sal e o hash SHA-256 (`SHA-256(sal + ":" + PIN)`) vão para o servidor.
   - **Desativar** tira o acesso (login e envio) depois da próxima sincronização do aparelho.
   - **Redefinir PIN** gera novo sal e hash.
4. A lista de autorizados fica no IndexedDB de cada aparelho, por isso o login funciona sem internet. Um inspetor novo só consegue entrar num aparelho depois que esse aparelho sincronizar.
5. **Administração → Configuração** (só ADMIN) troca URL/token e testa a conexão.

### Instalar no celular

- **Android (Chrome):** botão **Instalar app** na tela inicial do app (ou menu ⋮ → *Instalar app*).
- **iPhone (Safari):** **Compartilhar → Adicionar à Tela de Início** (o app mostra essa instrução no iPhone).

Depois de instalado, abra uma vez com internet para baixar tudo; a partir daí abre sem sinal.

---

## 6. Uso em campo

- **Nova inspeção:** frota (agrupada por unidade, mostra o modelo), data (hoje, sem data futura), horímetro, frente (padrão = frente da frota), inspetor (padrão = usuário), corrente girada, medidas e observação. Cada medida mostra o selo de % ao lado. O rodapé mostra o **índice da fase** (1ª vida: elo 50%, passo 70%, bucha 100%; 2ª vida/girada: todos 100%), quem governa e o pior entre roletes, motriz e rolete superior. O passo fica desabilitado no CH950.
- **Erros** (bloqueiam): sem frota, data ou horímetro; data futura; número inválido.
- **Avisos** (pedem "Salvar mesmo assim"): horímetro menor que o da última inspeção (registre na observação se foi zerado), avanço > 24 h/dia, data anterior à última inspeção, medida fora da faixa esperada do modelo, sem medida de elo.
- Depois de salva, a inspeção **não é editada nem apagada**. Para corrigir: o ADMIN cancela (com motivo) e o inspetor lança de novo.
- **Status:** *Guardada no aparelho* → *Enviada* (aguardando o agente) → *Processada* (no dashboard). *Cancelada* mostra o motivo e, se já estava no dashboard, "sai do dashboard na próxima atualização".
- **Envio:** automático por Background Sync (Android/Chrome), ao voltar a internet, ao abrir o app e a cada 60 s com o app aberto; botão **Enviar agora**. Faixa no topo: online/offline, itens na fila, último envio, última atualização do cadastro.
- **Intervenção (giro / destruição)** (botão na tela inicial, para a equipe de rodantes): frota, data, horímetro, tipo (GIRO – pino e bucha, ou DESTRUIÇÃO – corrente nova) e observação. Funciona sem internet e entra na fila como as inspeções. **Vale na próxima atualização do dashboard, mesmo sem a inspeção** (como uma OS sem confirmação): a fase da frota muda e o app já abre a próxima inspeção dessa frota na fase nova. Quando a inspeção detecta o giro/troca (entre a inspeção anterior e a que detectou, 7 dias de tolerância), a intervenção fica **confirmada**: vale o tipo da inspeção com a data e o horímetro lançados, sem duplicar o evento. Tipo lançado diferente do detectado gera alerta no auditor. Só o ADMIN cancela (com motivo).
- **Horímetro:** aceita o ponto de milhar (`17.740` = 17740 h) e vírgula decimal (`17.740,5`).
- **Plano B sem envio:** *Exportar fila (arquivo)* gera um `.json`; o ADMIN importa em **Administração → Inspeções → Importar arquivo** e o aparelho dele envia. Reimportar o mesmo arquivo não duplica.

---

## 7. Atualizar o dashboard – `sincronizar.py`

```bash
copy config.ini.exemplo config.ini        # Windows  (Linux: cp)
set RODANTES_TOKEN_AGENTE=<token do agente>   # ou [backend] token_arquivo
python sincronizar.py --config config.ini
```

Passos executados: baixa `leitura.json` (`autorizados`, `docs`, `cancelamentos`) → `rodantes_agente.py mesclar-base` (o script confere que **nenhum id da base sumiu**; se sumir, para sem marcar nada) → `rodantes_agente.py atualizar` → `exportar_dashboard.py` (confere os 16 datasets) → marca no backend `PROCESSADO`/`processado_em` nas inspeções que entraram na base e `sync: "OK"` nos cancelamentos → publica o cadastro de frotas a partir de `saida/Base_Rodantes.xlsx`, aba **Planejamento** (frota, modelo, unidade, frente, último horímetro e data, fase "1"/"2", prioridade; o que o plano não tiver é mantido do cadastro atual) → grava `dash/LEIAME_ATUALIZACAO.txt` (inspeções novas, canceladas e frotas com prioridade alterada).

Opções úteis: `--laudo`, `--entradas`, `--saida`, `--dash`, `--agente-dir`, `--python`, `--backend`, `--endpoint`, `--log`, `--seco` (roda tudo sem gravar no backend), `-v`. Se os cabeçalhos da aba Planejamento forem diferentes, informe-os em `[planejamento] col_*`. Log rotativo em `logs/sincronizar.log`. Código de saída: 0 ok, 1 falha de sincronização, 2 configuração, 3 erro inesperado.

Intervenções (giro/destruição) do app: o backend exporta, além de `autorizados`, `docs` e `cancelamentos`, a lista `eventos` (`[{"id": "EV_<frota>_<data>_<ts>", "autor", "data": {"tipo": "GIRO|DESTRUICAO|vazio", "frota", "data", "horimetro", "obs", ...}}]`). O `mesclar-base` guarda essa lista na `base_inspecoes_app.json` (só acrescenta); no `atualizar`, `aplicar_intervencoes_app()` usa a data/horímetro lançados no giro/troca **detectado na inspeção** (vale o tipo da inspeção) ou, sem detecção, cria o evento com o tipo lançado. Cancelamento usa a mesma chave `<matricula>__<id>`. Na planilha, ficam na aba `eventos`. O `sincronizar.py` marca como processadas as intervenções aplicadas (confirmadas ou não) e lista no LEIAME.

Para o responsável decidir com as últimas informações, o agente acrescenta por frota, no **Planejamento** (e safra) e no **Último rodante** (histórico), a **última inspeção lançada** (`ultima_inspecao_data`, `_horimetro`, `_inspetor`, `_origem` LAUDO/APP) e a **última intervenção** (`ultima_intervencao_data`, `_horimetro`, `_tipo`, `_situacao` APLICADA/AGUARDANDO INSPEÇÃO, `_obs`, `_por`). Esses campos vão para `frotas.json`, `safra_frotas.json` e `ultimo_rodante.json`; a lista completa vai para o dataset novo `intervencoes.json` e para a aba `Intervencoes_App` do `Base_Rodantes.xlsx`.

Detalhes que importam para o agente:
- `autorizados` exportado pelo backend lista **todos os inspetores cadastrados, inclusive desativados**. O backend já recusa, na chegada, inspeção de quem não está autorizado; e o `ler_inspecoes_app` descarta tudo de quem está fora da lista, então listar só os ativos apagaria do dashboard o histórico de quem foi desativado.
- No cadastro publicado, `ult_horimetro` vem de `horimetro_painel` (o valor lido no equipamento), não de `horimetro_atual` (acumulado corrigido após zeramento), porque o PWA compara com o que o inspetor digita. O resultado é o mesmo do `dash/cadastro_app.json` gerado pelo `exportar_dashboard.py` (o teste de integração confere).

O PWA **não** repete regras do agente: cancelada fora do cálculo, laudo prevalece sobre inspeção com mesma frota/data/horímetro, planejamento por tendência de desgaste e horímetro (1500 h até o giro e 1000 h na 2ª vida são só referência).

### Agendar

**Windows (Agendador de Tarefas)** – a cada 2 horas, das 6h às 22h:

```bat
schtasks /Create /TN "Rodantes - sincronizar" /SC HOURLY /MO 2 /ST 06:00 /DU 16:00 /TR "cmd /c cd /d C:\rodantes && C:\Python313\python.exe sincronizar.py --config config.ini"
```

Defina `RODANTES_TOKEN_AGENTE` como variável de ambiente **do usuário que executa a tarefa** (Sistema → Variáveis de ambiente) ou use `token_arquivo`.

**Linux (cron)** – a cada 2 horas:

```bash
0 */2 * * * cd /opt/rodantes && RODANTES_TOKEN_AGENTE="$(cat /opt/rodantes/segredos/token_agente)" python3 sincronizar.py --config config.ini >> logs/cron.log 2>&1
```

---

## 8. Testes

```bash
pip install -r requirements.txt
npm test                 # ITM × tabelas_itm.pct_desgaste, validações, Apps Script (planilha simulada), estrutura do PWA
npm run test:py          # API FastAPI e sincronizar.py com backend e agente falsos
npm run test:e2e         # Playwright: offline → recarregar offline → online sem duplicar; ADMIN cancela; não autorizado bloqueado
```

`tests/test_agente_real.py` roda o fluxo inteiro com o agente **real** (`rodantes_agente.py`, `exportar_dashboard.py`, `tabelas_itm.py`) e a API real, sobre um laudo sintético em CSV com ciclos completos de CH570 e CH950 e inspeções lançadas como o PWA lança: confere a base, os 16 datasets, a inspeção cancelada fora do cálculo, a duplicada do laudo ignorada, os status no backend e o cadastro publicado. `tests/test_sincronizar.py` usa um agente falso (`tests/fixtures/agente_falso/`) para testar os dois tipos de backend e as falhas (token errado, mescla que apaga registros). O e2e sobe a API real numa base temporária com PINs e frotas fictícios.

**Lighthouse (PWA):** a categoria PWA saiu do Lighthouse 12; use a versão 11:

```bash
npx lighthouse@11.7.1 http://localhost:8080/ --only-categories=pwa --chrome-flags="--headless=new"
```

Resultado nesta versão: PWA 100 (instalável, splash, theme color, ícone maskable), Acessibilidade 100, Boas práticas 100. O funcionamento offline é verificado pelo teste Playwright (o Lighthouse 11 não tem mais esse item).

---

## 9. Segurança – o que saber

- Não há tokens nem PINs no código. Tokens ficam nas Propriedades do script, em variáveis de ambiente ou no IndexedDB do aparelho (digitados pelo ADMIN).
- O login offline exige que o aparelho guarde o hash do PIN. Um PIN de 4 a 6 dígitos pode ser descoberto por força bruta por quem copiar o banco de um aparelho desbloqueado. Mitigações: o servidor só aceita envio com token de aparelho válido e de matrícula ativa; desative imediatamente quem sair; troque o token se um aparelho for perdido (vale para todos os aparelhos que usam aquele token, por isso prefira um token por grupo de aparelhos); bloqueio de 60 s após 5 PINs errados.
- O servidor confere matrícula e perfil a cada gravação; o perfil que vale é o do servidor, não o do aparelho.
- Inspeções são imutáveis; cancelamento é um registro novo (quem, quando, motivo). Nada é apagado.

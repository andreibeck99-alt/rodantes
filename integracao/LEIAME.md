# Intervenções no dashboard – o que a rotina diária precisa

O dashboard "Material Rodante CH570/CH950 – Clealco" é atualizado pela rotina do Claude
**"Rodantes – atualização diária do dashboard (14h)"**, que usa os arquivos do Projeto "Rodantes"
(não o `sincronizar.py` deste repositório). Para as intervenções da equipe de rodantes chegarem lá:

## 1. Agente e exportador do Projeto
Aplicar `intervencoes_para_o_projeto.patch` sobre `rodantes/rodantes_agente.py` e
`rodantes/exportar_dashboard.py` do Projeto (`patch -p1 < intervencoes_para_o_projeto.patch`).
O patch foi feito sobre a versão do Projeto gerada em 08/12/2026 11:22 (a que vai no `meta` dos JSON do
dashboard). Se o Projeto mudou depois, aplicar à mão: são blocos independentes.

O que ele acrescenta:
- `intervencoes_app()` / `aplicar_intervencoes_app()`: se a inspeção detectou o giro/troca (janela: inspeção
  anterior − 7 dias até a que detectou + 7 dias), a data e o horímetro lançados passam a valer para ele e vale o
  tipo da inspeção (**CONFIRMADA PELA INSPEÇÃO**). Sem detecção, **a intervenção cria o evento** com o tipo lançado
  e a fase da frota muda (**SEM CONFIRMAÇÃO DA INSPEÇÃO**); sem tipo, deduzido pela fase (1ª vida = giro,
  2ª vida = destruição). Quando a inspeção seguinte detectar, casa com a intervenção e não duplica.
- `mesclar_base_app()` guarda a lista `eventos` na base (só acrescenta).
- Por frota, em Planejamento / Safra / Último rodante: `ultima_inspecao_*` e `ultima_intervencao_*`.
- Dataset novo `intervencoes.json` (+ aba `Intervencoes_App` no Excel).
- Roda motriz: inclinação quase zero conta como sem tendência (antes estourava a data e derrubava a execução).

Com o laudo real e sem intervenções, os 17 JSON saem idênticos aos da versão do Projeto.

## 2. `importar_planilha.py` (Projeto)
Ler também a aba **`eventos`** da planilha (A1:L: id, autor, frota, tipo, data, horimetro, obs, status,
recebido_em, processado_em, aparelho, json) e gravar em `leitura.json` a chave:

```json
"eventos": [{"id": "EV_<frota>_<data>_<ts>", "autor": "<matricula>", "data": { ...objeto da coluna json... , "status": "<coluna status>"}}]
```

Os cancelamentos de intervenção já vêm na aba `cancelamentos`, com a mesma chave `<autor>__<id>`.

## 3. Rotina diária (passos)
- Passo 2: ler também a aba `eventos`.
- Passo 5: subir **18** JSON (os 17 + `intervencoes.json`) e atualizar `datasets/intervencoes`.
- Passo 6: marcar como PROCESSADO (colunas `status` e `processado_em` da aba `eventos`) as intervenções de
  `intervencoes.json` com situação CONFIRMADA PELA INSPEÇÃO ou SEM CONFIRMAÇÃO DA INSPEÇÃO.

## 4. Dashboard
Já preparado: fonte `intervencoes`, seção "Intervenções da equipe de rodantes" (aba Inspeções) e colunas de
última inspeção lançada / última intervenção no Planejamento e no Último rodante. A última inspeção é
calculada na própria página a partir de `inspecoes`, então já aparece; a intervenção aparece quando a rotina
começar a enviar `intervencoes.json`.

## 5. Apps Script (servidor do app)
Publicar a versão atual de `server/apps_script/Code.gs` (Implantar → Gerenciar implantações → ✏️ → Nova versão).
Sem ela o app mostra "Operação desconhecida: eventos" e as intervenções ficam na fila do celular (não se perdem).

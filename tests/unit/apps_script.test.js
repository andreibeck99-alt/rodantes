// Executa server/apps_script/Code.gs com uma planilha em memória (SpreadsheetApp falso).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

function ambiente(props) {
  const abas = {};
  function Aba(nome) {
    const dados = [];   // matriz de linhas
    const s = {
      nome, dados,
      getLastRow: () => dados.length,
      getMaxRows: () => 1000,
      setFrozenRows() {},
      getRange(r, c, nr, nc) {
        return {
          setNumberFormat() { return this; },
          setValues(v) { v.forEach((l, i) => { while (dados.length < r + i) dados.push([]); dados[r + i - 1] = l.map(String); }); return this; },
          getValues() { return dados.slice(r - 1, r - 1 + nr).map((l) => { const x = l.slice(c - 1, c - 1 + nc); while (x.length < nc) x.push(''); return x; }); },
          clearContent() { dados.splice(r - 1, nr); return this; }
        };
      }
    };
    return s;
  }
  const ss = { getSheetByName: (n) => abas[n] || null, insertSheet: (n) => (abas[n] = Aba(n)) };
  const ctx = {
    SpreadsheetApp: { getActiveSpreadsheet: () => ss, openById: () => ss },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => props[k] ?? null, setProperty: (k, v) => { props[k] = v; } }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: (s) => ({ texto: s, setMimeType() { return this; } }) },
    Utilities: {}, JSON, Date, Object, Array, String, Number, Math, isFinite, Error
  };
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../server/apps_script/Code.gs'), 'utf8'), ctx);
  ctx.configurarPlanilha();
  return { ctx, abas };
}

const post = (ctx, corpo) => JSON.parse(ctx.doPost({ postData: { contents: JSON.stringify(corpo) } }).texto);
const get = (ctx, p) => JSON.parse(ctx.doGet({ parameter: p }).texto);
const AP = 'tk-ap', AG = 'tk-ag';
const hash = (sal, pin) => crypto.createHash('sha256').update(sal + ':' + pin).digest('hex');
const reg = (autor, ts) => { const id = `9001_2026-11-20_${ts}`; return { id, autor, data: { id, frota: '9001', data: '2026-11-20', horimetro: 10.5, elo_le: 38, criado_por: autor } }; };

function preparar() {
  const e = ambiente({ TOKENS_APARELHO: AP, TOKEN_AGENTE: AG });
  e.abas.inspetores.dados.push(['900', 'Admin Teste', 'ADMIN', 's', hash('s', '1234'), 'TRUE', '', '']);
  return e;
}

test('token e operações exclusivas do agente', () => {
  const { ctx } = preparar();
  assert.equal(get(ctx, { op: 'cadastro', token: 'x' }).codigo, 'acesso');
  assert.equal(get(ctx, { op: 'cadastro', token: AP }).inspetores[0].matricula, '900');
  assert.equal(post(ctx, { op: 'exportar', token: AP }).codigo, 'acesso');
  assert.ok(post(ctx, { op: 'exportar', token: AG }).docs);
});

test('upsert por id sem duplicar; não autorizado recusado', () => {
  const { ctx, abas } = preparar();
  const ins = { matricula: '101', nome: 'Insp', perfil: 'INSPETOR', sal: 'a', pin_hash: hash('a', '4321'), ativo: true };
  assert.equal(post(ctx, { op: 'inspetor', token: AP, matricula: '101', inspetor: ins }).ok, false);   // só ADMIN
  assert.ok(post(ctx, { op: 'inspetor', token: AP, matricula: '900', inspetor: ins }).ok);
  for (let i = 0; i < 3; i++) {
    const r = post(ctx, { op: 'inspecoes', token: AP, registros: [reg('101', 1), reg('555', 2)] });
    assert.deepEqual(r.aceitos, ['9001_2026-11-20_1']);
    assert.equal(r.recusados[0].motivo, 'inspetor não autorizado');
  }
  assert.equal(abas.inspecoes.dados.length, 2);   // cabeçalho + 1
});

test('cancelamento só ADMIN, marcar, status e exportação no contrato do agente', () => {
  const { ctx } = preparar();
  post(ctx, { op: 'inspetor', token: AP, matricula: '900', inspetor: { matricula: '101', nome: 'I', perfil: 'INSPETOR', sal: 'a', pin_hash: hash('a', '1111'), ativo: true } });
  post(ctx, { op: 'inspecoes', token: AP, registros: [reg('101', 1)] });
  const id = '9001_2026-11-20_1', chave = '101__' + id;
  const c = { autor: '101', id, cancelado_por: '101', motivo_cancelamento: 'medida errada' };
  assert.equal(post(ctx, { op: 'cancelamento', token: AP, matricula: '101', cancelamento: c }).ok, false);
  post(ctx, { op: 'marcar', token: AG, processados: [{ id, processado_em: '2026-11-21T00:00:00Z' }], cancelamentos_ok: [] });
  c.cancelado_por = '900';
  const r = post(ctx, { op: 'cancelamento', token: AP, matricula: '900', cancelamento: c });
  assert.equal(r.cancelamento.estava_no_dashboard, true);
  post(ctx, { op: 'cancelamento', token: AP, matricula: '900', cancelamento: c });   // idempotente
  const e = post(ctx, { op: 'exportar', token: AG });
  assert.deepEqual(Object.keys(e).sort(), ['autorizados', 'cancelamentos', 'docs']);
  assert.deepEqual(Object.keys(e.cancelamentos), [chave]);
  assert.equal(e.docs[0].data.status, 'PROCESSADO');
  assert.deepEqual(Object.keys(e.docs[0]).sort(), ['autor', 'data', 'id']);
  post(ctx, { op: 'marcar', token: AG, processados: [], cancelamentos_ok: [chave] });
  const st = post(ctx, { op: 'status', token: AP, ids: [id], chaves: [chave] });
  assert.equal(st.inspecoes[id].status, 'PROCESSADO');
  assert.equal(st.cancelamentos[chave].sync, 'OK');
});

test('publicar cadastro substitui as frotas', () => {
  const { ctx } = preparar();
  assert.equal(post(ctx, { op: 'publicar_cadastro', token: AP, frotas: [] }).codigo, 'acesso');
  post(ctx, { op: 'publicar_cadastro', token: AG, frotas: [{ frota: '1', modelo: 'CH570', frente: '3', fase: '2' }, { frota: '2', modelo: 'CH950' }] });
  post(ctx, { op: 'publicar_cadastro', token: AG, frotas: [{ frota: '2', modelo: 'CH950', fase: '1', ult_horimetro: 50 }] });
  const c = get(ctx, { op: 'cadastro', token: AP });
  assert.equal(c.frotas.length, 1);
  assert.equal(c.frotas[0].ult_horimetro, 50);
  assert.ok(c.atualizado_em);
});

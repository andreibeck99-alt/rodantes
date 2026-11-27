// Testes do cálculo ITM (node --test). Compara app/itm.js com tabelas_itm.pct_desgaste.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { execFileSync } = require('node:child_process');

const RAIZ = path.resolve(__dirname, '..', '..');
const ITM = require(path.join(RAIZ, 'app', 'itm.js'));

// Compara com o tabelas_itm.py oficial da raiz do projeto (ou ITM_DIR).
const ITM_DIR = process.env.ITM_DIR || RAIZ;
const real = fs.existsSync(path.join(ITM_DIR, 'tabelas_itm.py'));
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');

function referencia(amostras) {
  const out = execFileSync(PY, [path.join(__dirname, 'itm_ref.py')], {
    input: JSON.stringify(amostras), env: { ...process.env, ITM_DIR }, encoding: 'utf8'
  });
  return JSON.parse(out);
}

/** Amostras: pontos da tabela, meios de faixa, abaixo do novo, extrapolação e saturação. */
function amostras() {
  const a = [];
  for (const modelo of Object.keys(ITM.TABELAS)) {
    for (const [comp, tab] of Object.entries(ITM.TABELAS[modelo])) {
      const passo = tab[10] - tab[9];
      const valores = [...tab];
      for (let i = 0; i < 10; i++) valores.push((tab[i] + tab[i + 1]) / 2, tab[i] + (tab[i + 1] - tab[i]) * 0.3);
      valores.push(tab[0] - (tab[1] - tab[0]) * 2);        // mais "novo" que o novo
      valores.push(tab[10] + passo * 2.5);                  // extrapola ~125%
      valores.push(tab[10] + passo * 9);                    // satura em 150%
      for (const v of valores) a.push([modelo, comp, Math.round(v * 1000) / 1000]);
    }
  }
  return a;
}

test('tabelas carregadas para CH570 e CH950, 11 pontos cada', () => {
  for (const m of ['CH570', 'CH950']) {
    assert.ok(ITM.TABELAS[m], `falta ${m}`);
    for (const [c, t] of Object.entries(ITM.TABELAS[m])) assert.equal(t.length, 11, `${m}/${c}`);
  }
  assert.ok(!ITM.temTabela('CH950', 'passo'), 'CH950 não tem tabela de passo');
  assert.ok(real, 'tabelas_itm.py não encontrado');
  assert.equal(ITM.ITM_FICTICIO, false, 'rode tools/gerar_itm_js.py com o tabelas_itm.py real');
});

test('pctDesgaste igual a tabelas_itm.pct_desgaste (amostras dos dois modelos)', () => {
  const a = amostras();
  const ref = referencia(a);
  assert.equal(ref.length, a.length);
  a.forEach(([m, c, v], i) => {
    const js = ITM.pctDesgaste(m, c, v);
    if (ref[i] === null) return assert.equal(js, null, `${m}/${c}/${v}`);
    assert.ok(Math.abs(js - ref[i]) < 1e-6, `${m}/${c} medida ${v}: JS ${js} × PY ${ref[i]}`);
  });
});

test('pontos exatos da tabela dão 0%, 10% … 100%', () => {
  for (const m of Object.keys(ITM.TABELAS)) for (const [c, t] of Object.entries(ITM.TABELAS[m]))
    t.forEach((v, i) => assert.ok(Math.abs(ITM.pctDesgaste(m, c, v) - i * 10) < 1e-9, `${m}/${c}/${i}`));
});

test('extrapola até 150% e medida em branco não vira desgaste', () => {
  const t = ITM.TABELAS.CH570.elo;
  assert.equal(ITM.pctDesgaste('CH570', 'elo', t[10] - 1000), 150);
  assert.ok(ITM.pctDesgaste('CH570', 'elo', t[10] - (t[9] - t[10])) > 109.99);
  for (const v of ['', '  ', null, undefined, 'abc']) assert.equal(ITM.pctDesgaste('CH570', 'elo', v), null);
});

test('aceita vírgula decimal', () => {
  const t = ITM.TABELAS.CH950.bucha;
  const txt = String(t[3]).replace('.', ',');
  assert.ok(Math.abs(ITM.pctDesgaste('CH950', 'bucha', txt) - 30) < 1e-9);
  assert.equal(ITM.numero('1.234,5'), 1234.5);
  assert.equal(ITM.numero('12,5'), 12.5);
});

test('selos: verde < 70, amarelo 70–99, vermelho ≥ 100', () => {
  assert.equal(ITM.corSelo(0), 'verde');
  assert.equal(ITM.corSelo(69.9), 'verde');
  assert.equal(ITM.corSelo(70), 'amarelo');
  assert.equal(ITM.corSelo(99.9), 'amarelo');
  assert.equal(ITM.corSelo(100), 'vermelho');
  assert.equal(ITM.corSelo(null), '');
});

test('limites do índice copiados de LIMITE_GIRO / LIMITE_DESTRUICAO', () => {
  const ref = JSON.parse(execFileSync(PY, ['-c', 'import sys,json;sys.path.insert(0,sys.argv[1]);import tabelas_itm as t;print(json.dumps([t.LIMITE_GIRO,t.LIMITE_DESTRUICAO]))', ITM_DIR], { encoding: 'utf8' }));
  for (const [fase, lim] of [[1, ref[0]], [2, ref[1]]]) {
    for (const [k, v] of Object.entries(lim)) assert.equal(ITM.LIMITES[fase][k.toLowerCase()], v, `fase ${fase} ${k}`);
  }
});

test('índice usa o % da MÉDIA das medidas LE/LD, como o agente', () => {
  const T = ITM.TABELAS.CH570;
  // LE no ponto de 30% e LD no ponto de 50%: média das medidas cai no ponto de 40% (tabela CH570)
  const f0 = { elo_le: T.elo[3], elo_ld: T.elo[5] };
  const mediaMm = (T.elo[3] + T.elo[5]) / 2;
  const pctMedia = ITM.pctDesgaste('CH570', 'elo', mediaMm);
  const [ref] = referencia([['CH570', 'elo', mediaMm]]);
  assert.ok(Math.abs(pctMedia - ref) < 1e-9);
  assert.equal(ITM.previa('CH570', f0, 1).indice, Math.round(pctMedia / 50 * 100));
  // lados em faixas diferentes da tabela: % da média ≠ média dos %
  const f1 = { bucha_le: T.bucha[2], bucha_ld: T.bucha[6] };
  const pm = ITM.pctDesgaste('CH570', 'bucha', (T.bucha[2] + T.bucha[6]) / 2);
  assert.equal(ITM.previa('CH570', f1, 1).componentes[0].pct, pm);
});

test('índice 1ª vida usa elo 50, passo 70, bucha 100', () => {
  const T = ITM.TABELAS.CH570;
  // elo ~40% -> 80; passo 60% -> 85,7; bucha 90% -> 90  => bucha governa, índice 90
  const f = { elo_le: T.elo[3], elo_ld: T.elo[5], passo_le: T.passo[6], passo_ld: T.passo[6], bucha_le: T.bucha[9], bucha_ld: T.bucha[9] };
  const p = ITM.previa('CH570', f, 1);
  assert.equal(p.indice, 90);
  assert.equal(p.governa, 'bucha');
  const p2 = ITM.previa('CH570', f, 2);       // 2ª vida: todos 100 -> bucha 90
  assert.equal(p2.indice, 90);
  const g = { elo_le: T.elo[4], elo_ld: '' }; // só LE: 40% / 50 -> 80
  assert.equal(ITM.previa('CH570', g, 1).indice, 80);
  assert.equal(ITM.previa('CH570', g, 1).governa, 'elo');
});

test('CH950 ignora passo no índice; pior entre roletes, motriz e superior', () => {
  const T = ITM.TABELAS.CH950;
  const f = { elo_le: T.elo[2], elo_ld: T.elo[2], passo_le: 999, rol_inf_le3: T.rol_inf[8], motriz_ld: T.motriz[5], rol_sup_le: T.rol_sup[1], guia_le: T.guia[10] };
  const p = ITM.previa('CH950', f, 1);
  assert.equal(p.indice, 40);
  assert.equal(p.governa, 'elo');
  assert.equal(p.pior.campo, 'rol_inf_le3');
  assert.ok(Math.abs(p.pior.pct - 80) < 1e-9);
  assert.equal(ITM.previa('CH950', {}, 1).indice, null);
});

test('faixa esperada: novo − 50% da faixa até limite + 100% da faixa', () => {
  const t = ITM.TABELAS.CH570.elo; const faixa = t[0] - t[10];
  assert.ok(!ITM.foraDaFaixa('CH570', 'elo', t[0] + faixa * 0.49));
  assert.ok(ITM.foraDaFaixa('CH570', 'elo', t[0] + faixa * 0.51));
  assert.ok(!ITM.foraDaFaixa('CH570', 'elo', t[10] - faixa * 0.99));
  assert.ok(ITM.foraDaFaixa('CH570', 'elo', t[10] - faixa * 1.01));
  const p = ITM.TABELAS.CH570.passo; const fp = p[10] - p[0]; // passo cresce com o desgaste
  assert.ok(ITM.foraDaFaixa('CH570', 'passo', p[0] - fp * 0.6));
  assert.ok(!ITM.foraDaFaixa('CH570', 'passo', p[10] + fp * 0.9));
});

test('referências da ficha: novo, giro e 100% saem da tabela oficial', () => {
  for (const m of Object.keys(ITM.TABELAS)) for (const [c, t] of Object.entries(ITM.TABELAS[m])) {
    for (let i = 0; i <= 10; i++) assert.ok(Math.abs(ITM.medidaNoPct(m, c, i * 10) - t[i]) < 1e-9, `${m}/${c}/${i}`);
    const p = ITM.medidaNoPct(m, c, 37);          // inverso do pctDesgaste
    assert.ok(Math.abs(ITM.pctDesgaste(m, c, p) - 37) < 1e-9, `${m}/${c} inverso`);
  }
  const T = ITM.TABELAS.CH570;
  const e1 = ITM.referencias('CH570', 'elo', 1);
  assert.equal(e1.novo, T.elo[0]); assert.equal(e1.troca, T.elo[10]);
  assert.equal(e1.pctGiro, ITM.LIMITES[1].elo); assert.ok(Math.abs(e1.giro - T.elo[5]) < 1e-9);   // 50% = ponto da tabela
  assert.equal(ITM.referencias('CH570', 'passo', 1).pctGiro, ITM.LIMITES[1].passo);
  assert.equal(ITM.referencias('CH570', 'bucha', 1).giro, null);                                  // bucha: limite 100% = troca
  assert.equal(ITM.referencias('CH570', 'elo', 2).giro, null);                                    // 2ª vida: só troca
  assert.equal(ITM.referencias('CH950', 'passo', 1), null);                                       // CH950 sem tabela de passo
  assert.equal(ITM.referencias('CH950', 'guia', 1).crescente, true);                              // roda guia: profundidade
});

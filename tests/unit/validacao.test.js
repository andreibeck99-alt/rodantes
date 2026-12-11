const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const ITM = require(path.resolve(__dirname, '../../app/itm.js'));
globalThis.ITM = ITM;
const { validar } = require(path.resolve(__dirname, '../../app/validacao.js'));

const T = ITM.TABELAS.CH570;
const base = { frota: '9001', data: '2026-11-20', horimetro: '1000,5', elo_le: String(T.elo[2]) };
const campos = (r) => r.map((x) => x.campo);

test('bloqueia sem frota, data ou horímetro e data futura', () => {
  const r = validar({}, { modelo: 'CH570', hoje: '2026-11-26' });
  assert.deepEqual(campos(r.erros).sort(), ['data', 'frota', 'horimetro']);
  const f = validar({ ...base, data: '2026-11-27' }, { modelo: 'CH570', hoje: '2026-11-26' });
  assert.ok(f.erros.some((e) => /futura/.test(e.msg)));
});

test('ficha correta sem avisos', () => {
  const r = validar(base, { modelo: 'CH570', hoje: '2026-11-26', ultima: { data: '2026-11-10', horimetro: 900 } });
  assert.equal(r.erros.length, 0);
  assert.equal(r.avisos.length, 0);
});

test('avisa horímetro menor, data anterior e avanço > 24 h/dia', () => {
  const ctx = (u) => ({ modelo: 'CH570', hoje: '2026-11-26', ultima: u });
  assert.ok(validar(base, ctx({ data: '2026-11-10', horimetro: 1200 })).avisos.some((a) => /zerado/.test(a.msg)));
  assert.ok(validar(base, ctx({ data: '2026-11-22', horimetro: 900 })).avisos.some((a) => /anterior/.test(a.msg)));
  assert.ok(validar(base, ctx({ data: '2026-11-18', horimetro: 900 })).avisos.some((a) => /h\/dia/.test(a.msg)));  // 100,5 h em 2 dias
  assert.ok(!validar(base, ctx({ data: '2026-11-15', horimetro: 900 })).avisos.length);                          // 100,5 h em 5 dias
});

test('avisa medida fora da faixa e falta de elo; passo ignorado no CH950', () => {
  const r = validar({ ...base, elo_le: '10', bucha_le: '47' }, { modelo: 'CH570', hoje: '2026-11-26' });
  assert.ok(r.avisos.some((a) => a.campo === 'elo_le' && /fora da faixa/.test(a.msg)));
  const s = validar({ frota: '1', data: '2026-11-01', horimetro: '5', bucha_le: '50', passo_le: 'x' }, { modelo: 'CH950', hoje: '2026-11-26' });
  assert.equal(s.erros.length, 0);
  assert.ok(s.avisos.some((a) => /Sem medida de elo/.test(a.msg)));
});

test('medida não numérica bloqueia', () => {
  const r = validar({ ...base, rol_inf_ld4: 'abc' }, { modelo: 'CH570', hoje: '2026-11-26' });
  assert.ok(r.erros.some((e) => e.campo === 'rol_inf_ld4'));
});

test('elevador: vazio ok, número inválido bloqueia, acima de 5 mm avisa', () => {
  const ctx = { modelo: 'CH570', hoje: '2026-11-26' };
  assert.equal(validar({ ...base, elevador_le: '', elevador_ld: '' }, ctx).erros.length, 0);
  const ok = validar({ ...base, elevador_le: '1,5', elevador_ld: '3,25' }, ctx);
  assert.equal(ok.erros.length + ok.avisos.length, 0);
  assert.ok(validar({ ...base, elevador_le: 'abc' }, ctx).erros.some((e) => e.campo === 'elevador_le'));
  assert.ok(validar({ ...base, elevador_ld: '325' }, ctx).avisos.some((a) => a.campo === 'elevador_ld' && /acima do usual/.test(a.msg)));
});

test('lançamento de giro/destruição: obrigatórios, data futura e avisos de fase e horímetro', () => {
  const { validarEvento } = require(path.resolve(__dirname, '../../app/validacao.js'));
  const ev = { tipo: 'GIRO', frota: '9001', data: '2026-11-20', horimetro: '1500' };
  const ctx = { hoje: '2026-11-26', fase: '1', ultima: { data: '2026-11-10', horimetro: 1400 } };
  assert.deepEqual(validarEvento(ev, ctx), { erros: [], avisos: [] });
  assert.deepEqual(validarEvento({}, ctx).erros.map((e) => e.campo).sort(), ['data', 'frota', 'horimetro', 'tipo']);   // tipo obrigatório
  assert.ok(validarEvento({ ...ev, tipo: '' }, ctx).erros.some((e) => e.campo === 'tipo'));
  assert.ok(validarEvento({ ...ev, tipo: 'TROCA' }, ctx).erros.some((e) => e.campo === 'tipo'));
  assert.ok(validarEvento({ ...ev, data: '2026-11-27' }, ctx).erros.some((e) => /futura/.test(e.msg)));
  assert.ok(validarEvento(ev, { ...ctx, fase: '2' }).avisos.some((a) => /já consta como girada/.test(a.msg)));
  assert.ok(validarEvento({ ...ev, tipo: 'DESTRUICAO' }, ctx).avisos.some((a) => /1ª vida/.test(a.msg)));
  assert.equal(validarEvento({ ...ev, tipo: 'DESTRUICAO' }, { ...ctx, fase: '2' }).avisos.length, 0);
  assert.ok(validarEvento({ ...ev, horimetro: '1300' }, ctx).avisos.some((a) => /menor/.test(a.msg)));
  assert.ok(validarEvento({ ...ev, horimetro: '9000' }, ctx).avisos.some((a) => /h\/dia/.test(a.msg)));
  assert.ok(validarEvento({ ...ev, data: '2026-11-01' }, ctx).avisos.some((a) => /anterior/.test(a.msg)));
});

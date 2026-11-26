// Confere o precache do service worker, o manifest e a versão.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const APP = path.resolve(__dirname, '../../app');
const sw = fs.readFileSync(path.join(APP, 'sw.js'), 'utf8');

test('todo arquivo do precache existe e todo JS/CSS do app está no precache', () => {
  const lista = JSON.parse(sw.match(/var ARQUIVOS = (\[[\s\S]*?\]);/)[1].replace(/'/g, '"'));
  for (const f of lista.filter((f) => f !== './')) assert.ok(fs.existsSync(path.join(APP, f)), 'falta ' + f);
  for (const f of fs.readdirSync(APP).filter((f) => /\.(js|css|html|webmanifest)$/.test(f) && f !== 'sw.js')) assert.ok(lista.includes(f), f + ' fora do precache');
  for (const f of fs.readdirSync(path.join(APP, 'icons'))) assert.ok(lista.includes('icons/' + f), 'icons/' + f + ' fora do precache');
});

test('versão do app igual à do cache do service worker', () => {
  const vSw = sw.match(/var VERSAO = '([^']+)'/)[1];
  const vApp = fs.readFileSync(path.join(APP, 'app.js'), 'utf8').match(/var VERSAO_APP = '([^']+)'/)[1];
  assert.equal(vApp, vSw);
});

test('manifest conforme o pedido', () => {
  const m = JSON.parse(fs.readFileSync(path.join(APP, 'manifest.webmanifest'), 'utf8'));
  assert.equal(m.name, 'Inspeção de Rodantes');
  assert.equal(m.short_name, 'Rodantes');
  assert.equal(m.display, 'standalone');
  assert.equal(m.theme_color, '#FFC000');
  for (const t of ['192x192', '512x512']) {
    const i = m.icons.find((x) => x.sizes === t && x.type === 'image/png');
    assert.ok(i, t);
    const png = fs.readFileSync(path.join(APP, i.src));
    assert.equal(png.readUInt32BE(16) + 'x' + png.readUInt32BE(20), t);
  }
});

test('nenhum dado em localStorage', () => {
  for (const f of fs.readdirSync(APP).filter((f) => f.endsWith('.js'))) {
    assert.ok(!/(localStorage|sessionStorage)\s*(\.\w|\[)/.test(fs.readFileSync(path.join(APP, f), 'utf8')), f);
  }
});

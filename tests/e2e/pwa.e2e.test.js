// Teste ponta a ponta do PWA com Playwright (Chromium) + API FastAPI real.
// Rodar: node --test tests/e2e/   (ou npm run test:e2e)
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { spawn, execFileSync } = require('node:child_process');
const { chromium } = require('playwright');

const RAIZ = path.resolve(__dirname, '..', '..');
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const PORTA_API = 18765, PORTA_APP = 18766;
const API = `http://127.0.0.1:${PORTA_API}`;
const APP = `http://localhost:${PORTA_APP}/`;             // localhost = contexto seguro (SW + crypto.subtle)
const TK_AP = 'tk-aparelho-e2e', TK_AG = 'tk-agente-e2e'; // tokens só de teste
const PIN_ADMIN = '1357', PIN_INSP = '2468';             // PINs fictícios só de teste

let tmp, env, procs = [], browser;

function esperarUrl(url, ms = 20000) {
  const fim = Date.now() + ms;
  return new Promise((ok, erro) => {
    (function tenta() {
      fetch(url).then((r) => (r.status < 500 ? ok() : Promise.reject())).catch(() => {
        if (Date.now() > fim) erro(new Error('não subiu: ' + url)); else setTimeout(tenta, 200);
      });
    })();
  });
}

async function api(caminho, opcoes = {}) {
  const r = await fetch(API + caminho, { ...opcoes, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${opcoes.token || TK_AG}` } });
  return r.json();
}

test.before(async () => {
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'rodantes-e2e-'));
  env = { ...process.env, RODANTES_DB: path.join(tmp, 'e2e.db'), RODANTES_TOKENS_APARELHO: TK_AP, RODANTES_TOKEN_AGENTE: TK_AG };
  const app = path.join(RAIZ, 'server', 'api', 'app.py');
  execFileSync(PY, [app, 'criar-admin', '--matricula', '900', '--nome', 'Responsável Teste', '--pin', PIN_ADMIN], { env });
  execFileSync(PY, [app, 'criar-admin', '--matricula', '101', '--nome', 'Inspetor Teste', '--perfil', 'INSPETOR', '--pin', PIN_INSP], { env });
  execFileSync(PY, [app, 'criar-admin', '--matricula', '102', '--nome', 'Rodantes Teste', '--perfil', 'INSPETOR', '--pin', PIN_INSP], { env });
  execFileSync(PY, [app, 'importar-frotas', path.join(RAIZ, 'server', 'exemplo_frotas.json')], { env });
  procs.push(spawn(PY, [app, 'servir', '--port', String(PORTA_API)], { env, stdio: 'ignore' }));
  // servidor que imita o Cloudflare Pages (redireciona index.html -> /), onde o app é publicado
  procs.push(spawn(process.execPath, [path.join(__dirname, 'servidor_cloudflare.js'), path.join(RAIZ, 'app'), String(PORTA_APP)], { stdio: 'ignore' }));
  await Promise.all([esperarUrl(API + '/api/saude'), esperarUrl(APP)]);
  browser = await chromium.launch();
});

test.after(async () => {
  if (browser) await browser.close();
  procs.forEach((p) => p.kill());
});

/** Abre um "aparelho" novo, configura o servidor e faz login. */
async function aparelho(matricula, pin) {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: 'pt-BR', serviceWorkers: 'allow' });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => console.error('[pageerror]', e.message));
  await page.goto(APP);
  await page.waitForSelector('body[data-pronto="1"]');
  await page.locator('#form-setup select[name=backend]').selectOption('api');
  await page.fill('#form-setup input[name=endpoint]', API);
  await page.fill('#form-setup input[name=token]', TK_AP);
  await page.click('#form-setup button[type=submit]');
  await page.waitForSelector('#tela-login:not([hidden])');
  if (matricula) await login(page, matricula, pin);
  // garante que o service worker já controla a página (para abrir offline)
  await page.evaluate(() => navigator.serviceWorker.ready);
  if (!(await page.evaluate(() => !!navigator.serviceWorker.controller))) { await page.reload(); await page.waitForSelector('body[data-pronto="1"]'); }
  return { ctx, page };
}

async function login(page, matricula, pin) {
  await page.fill('#login-matricula', matricula);
  await page.fill('#login-pin', pin);
  await page.click('#form-login button[type=submit]');
  await page.waitForSelector('#tela-inicio:not([hidden])');
}

/** Espera o texto de um elemento casar com a expressão (mensagens são assíncronas). */
async function esperaTexto(page, sel, re) {
  await page.waitForFunction(([s, src]) => { const el = document.querySelector(s); return el && new RegExp(src).test(el.textContent); }, [sel, re.source], { timeout: 10000 });
  return page.textContent(sel);
}

async function contarNoServidor(id) {
  const e = await api('/api/exportar');
  return e.docs.filter((d) => d.id === id).length;
}

test('lança offline, recarrega offline, volta online e envia sem duplicar', async () => {
  const { ctx, page } = await aparelho('101', PIN_INSP);
  assert.equal(await page.isVisible('#btn-admin'), false, 'inspetor não vê Administração');

  await ctx.setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  await page.click('[data-ir="ficha"]');
  await page.selectOption('#c-frota', '9001');
  assert.match(await page.textContent('#info-frota'), /CH570 · Clementina/);
  assert.equal(await page.inputValue('#c-frente'), 'F01', 'frente padrão = frente da frota');
  // mínimo e máximo da tabela ITM oficial embaixo de cada campo
  assert.equal(await page.textContent('[data-faixa="elo_le"]'), 'mín\u00a086,5 · máx\u00a098,0');
  assert.equal(await page.textContent('[data-faixa="elo_ld"]'), 'mín\u00a086,5 · máx\u00a098,0');
  assert.equal(await page.textContent('[data-faixa="rol_inf_ld8"]'), 'mín\u00a0176,0 · máx\u00a0200,0');
  assert.equal(await page.textContent('[data-faixa="guia_le"]'), 'mín\u00a023,0 · máx\u00a032,0');
  await page.fill('#c-horimetro', '1000,5');
  await page.fill('#c-elo_le', '93,9');     // CH570: 40%
  await page.fill('#c-elo_ld', '93,9');
  await page.fill('#c-bucha_le', '4,9');     // CH570: 90%
  assert.equal(await page.textContent('[data-selo="elo_le"]'), '40%');
  assert.match(await page.getAttribute('[data-selo="elo_le"]', 'class'), /verde/);
  assert.match(await page.getAttribute('[data-selo="bucha_le"]', 'class'), /amarelo/);   // 90%
  assert.equal(await page.textContent('#previa-indice'), '90');                         // bucha 90/100 > elo 40/50=80
  assert.equal(await page.textContent('#previa-governa'), 'Bucha');
  await page.fill('#c-elevador_le', '1,5');
  await page.fill('#c-elevador_ld', '2');
  await page.fill('#c-obs_elevador', 'elevador ok');
  assert.equal(await page.textContent('[data-faixa="elevador_le"]'), '');   // sem tabela ITM
  await page.fill('#c-obs', 'teste e2e (dados fictícios)');
  await page.click('#btn-salvar');
  await page.waitForSelector('#tela-lista:not([hidden])');
  await page.waitForSelector('.item .status.local');
  assert.match(await page.textContent('.item .status'), /Guardada no aparelho/);
  assert.equal(await page.getAttribute('#faixa-fila', 'data-qtd'), '1');
  const id = await page.getAttribute('.item', 'data-id');
  assert.match(id, /^9001_\d{4}-\d{2}-\d{2}_\d+$/);

  // recarrega SEM internet: o app abre pelo cache do service worker e mantém a inspeção
  await page.reload();
  await page.waitForSelector('body[data-pronto="1"]');
  assert.equal(await page.textContent('#faixa-rede'), 'Offline');
  await page.goto(APP + '#lista');
  await page.waitForSelector('.item .status.local');
  assert.equal(await contarNoServidor(id), 0);

  // volta a internet: envia
  await ctx.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.waitForSelector('.item .status.enviada', { timeout: 20000 });
  assert.equal(await page.getAttribute('#faixa-fila', 'data-qtd'), '0');
  assert.equal(await contarNoServidor(id), 1);

  // reenvio forçado (mesmo id de novo na fila + sincronizações simultâneas): continua 1
  await page.evaluate(async (rid) => {
    await DB.put('fila_envio', { id: 'inspecao:' + rid, tipo: 'inspecao', ref: rid, tentativas: 0, criado_em: new Date().toISOString() });
    const r = await DB.get('inspecoes', rid); r.estado = 'LOCAL'; await DB.put('inspecoes', r);
    await Promise.all([Sync.executar('t1'), Sync.executar('t2'), Sync.executar('t3')]);
  }, id);
  await page.waitForFunction(() => document.querySelector('#faixa-fila').dataset.qtd === '0');
  assert.equal(await contarNoServidor(id), 1, 'não duplicou no servidor');
  const doc = (await api('/api/exportar')).docs.find((d) => d.id === id);
  assert.equal(doc.autor, '101');
  for (const k of ['id', 'frota', 'data', 'horimetro', 'frente', 'inspetor', 'girada', 'obs', 'elo_le', 'rol_inf_ld8', 'guia_ld',
    'modelo', 'unidade', 'indice_previa', 'avisos', 'status', 'criado_em', 'criado_por', 'origem']) assert.ok(k in doc.data, 'falta ' + k);
  assert.equal(doc.data.horimetro, 1000.5);
  assert.equal(doc.data.indice_previa, 90);
  assert.equal(doc.data.origem, 'PWA');
  assert.equal(doc.data.rol_inf_le1, null);
  assert.equal(doc.data.elevador_le, 1.5);
  assert.equal(doc.data.elevador_ld, 2);
  assert.equal(doc.data.obs_elevador, 'elevador ok');
  await ctx.close();
});

test('ADMIN cancela com motivo e o status muda', async () => {
  // inspeção do inspetor 101 já processada pelo agente
  const id = '9002_2026-11-20_1700000000000';
  await api('/api/inspecoes', { method: 'POST', token: TK_AP, body: JSON.stringify({ registros: [{ id, autor: '101',
    data: { id, frota: '9002', data: '2026-11-20', horimetro: 2500, criado_por: '101', modelo: 'CH570', unidade: 'Clementina', inspetor: 'Inspetor Teste', indice_previa: 50 } }] }) });
  await api('/api/marcar', { method: 'POST', body: JSON.stringify({ processados: [{ id, processado_em: '2026-11-21T08:00:00Z' }], cancelamentos_ok: [] }) });

  const { ctx, page } = await aparelho('900', PIN_ADMIN);
  assert.equal(await page.isVisible('#btn-admin'), true);
  // Administração → Configuração → Testar conexão: leitura e envio separados
  await page.click('[data-ir="admin"]');
  await page.click('[data-aba="config"]');
  await page.click('#btn-testar');
  const teste = await esperaTexto(page, '#msg-config', /Envio OK/);
  assert.match(teste, /✓ Leitura OK \(4 frotas/);
  await page.click('#tela-admin [data-ir="inicio"]');
  await page.click('[data-ir="lista"]');
  await page.click('#btn-baixar-todas');
  const item = page.locator(`.item[data-id="${id}"]`);
  await item.locator('.status.processada').waitFor();
  await item.locator('.btn-cancelar').click();
  await page.click('#modal-botoes .perigo');                       // sem motivo: não deixa
  await esperaTexto(page, '#msg-cancel', /motivo/);
  await page.fill('#motivo-cancel', 'Horímetro digitado errado');
  await page.click('#modal-botoes .perigo');
  await item.locator('.status.cancelada').waitFor();
  assert.match(await item.locator('.status-extra').textContent(), /Sai do dashboard na próxima atualização/);
  assert.equal(await item.locator('.btn-cancelar').count(), 0);

  // chega ao servidor com motivo, quem e quando
  const chave = `101__${id}`;
  for (let i = 0; i < 50 && !(await api('/api/exportar')).cancelamentos[chave]; i++) await new Promise((r) => setTimeout(r, 200));
  const c = (await api('/api/exportar')).cancelamentos[chave];
  assert.equal(c.cancelado_por, '900');
  assert.equal(c.motivo_cancelamento, 'Horímetro digitado errado');
  assert.equal(c.estava_no_dashboard, true);
  assert.equal(c.status_anterior, 'PROCESSADO');
  assert.equal(c.sync, 'PENDENTE');
  // nada foi apagado
  assert.equal((await api('/api/exportar')).docs.filter((d) => d.id === id).length, 1);

  // agente aplica -> sync OK -> aparelho mostra "Removida do dashboard"
  await api('/api/marcar', { method: 'POST', body: JSON.stringify({ processados: [], cancelamentos_ok: [chave] }) });
  await page.click('#tela-lista [data-ir="inicio"]');
  await page.click('#btn-sync');
  await page.click('#tela-inicio [data-ir="lista"]');
  await item.locator('.status-extra', { hasText: 'Removida do dashboard' }).waitFor({ timeout: 15000 });
  await ctx.close();
});

test('inspetor não autorizado é bloqueado', async () => {
  const { ctx, page } = await aparelho(null);
  await page.fill('#login-matricula', '555');
  await page.fill('#login-pin', '1234');
  await page.click('#form-login button[type=submit]');
  await esperaTexto(page, '#msg-login', /não autorizada/);
  assert.equal(await page.isVisible('#tela-inicio'), false);
  // PIN errado também bloqueia
  await page.fill('#login-matricula', '101');
  await page.fill('#login-pin', '0000');
  await page.click('#form-login button[type=submit]');
  await esperaTexto(page, '#msg-login', /PIN incorreto/);
  // ficha forjada de quem não está na lista: o servidor recusa
  const r = await page.evaluate(async ([url, tk]) => {
    const ad = Adaptadores.criar({ backend: 'api', endpoint: url, token: tk });
    const id = '9001_2026-11-25_1';
    return ad.enviarInspecoes([{ id, autor: '555', data: { id, frota: '9001', data: '2026-11-25', horimetro: 1, criado_por: '555' } }], '555');
  }, [API, TK_AP]);
  assert.deepEqual(r.aceitos, []);
  assert.equal(r.recusados[0].motivo, 'inspetor não autorizado');
  // ADMIN desativa o 101 -> o aparelho do 101 perde o acesso após sincronizar
  const admin = await aparelho('900', PIN_ADMIN);
  await admin.page.click('[data-ir="admin"]');
  await admin.page.click('[data-acao="ativo"][data-m="101"]');
  await admin.page.click('#modal-botoes .perigo');
  await esperaTexto(admin.page, '#lista-inspetores', /DESATIVADO/);
  const ativo101 = async () => (await api('/api/cadastro')).inspetores.find((i) => i.matricula === '101').ativo;
  for (let i = 0; i < 75 && (await ativo101()); i++) await new Promise((r) => setTimeout(r, 200));
  assert.equal(await ativo101(), false, 'desativação chegou ao servidor');
  await page.evaluate(() => Sync.executar('teste'));
  await page.fill('#login-matricula', '101');
  await page.fill('#login-pin', PIN_INSP);
  await page.click('#form-login button[type=submit]');
  await esperaTexto(page, '#msg-login', /desativado/);
  await admin.ctx.close();
  await ctx.close();
});

test('equipe de rodantes registra intervenção offline; envia, fase não muda sem a inspeção e ADMIN cancela', async () => {
  const { ctx, page } = await aparelho('102', PIN_INSP);   // 101 é desativado no teste anterior
  await ctx.setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event('offline')));
  await page.click('#btn-evento');
  await page.waitForSelector('#tela-evento:not([hidden])');
  // sem frota/horímetro: bloqueia; tipo é opcional
  await page.click('#btn-salvar-evento');
  await esperaTexto(page, '#modal-corpo', /Escolha a frota/);
  await page.click('#modal-botoes .primario');
  await page.selectOption('#e-frota', '9501');
  await page.fill('#e-horimetro', '1.300');      // ponto de milhar = 1300 h
  await page.check('#form-evento input[value="GIRO"]', { force: true });
  await esperaTexto(page, '#e-info', /pela inspeção: 1ª vida/);
  await page.fill('#e-obs', 'OS 123 – giro na oficina (teste)');
  await page.click('#btn-salvar-evento');
  await esperaTexto(page, '#modal-titulo', /Confirmar lançamento/);
  await page.click('#modal-botoes .primario');
  await page.waitForSelector('#tela-lista:not([hidden])');
  const item = page.locator('.item.evento').first();
  await item.locator('.status.local').waitFor();
  assert.match(await item.textContent(), /GIRO · Frota 9501/);
  const id = await item.getAttribute('data-id');
  assert.match(id, /^EV_9501_\d{4}-\d{2}-\d{2}_\d+$/);

  // a fase segue a inspeção: a ficha da 9501 continua abrindo como 1ª vida (girada = NÃO)
  await page.click('#tela-lista [data-ir="inicio"]');
  await page.click('[data-ir="ficha"]');
  await page.selectOption('#c-frota', '9501');
  await page.waitForTimeout(500);
  assert.equal(await page.isChecked('input[name="girada"][value="NÃO"]'), true);
  await page.click('#tela-ficha [data-ir="inicio"]');

  // volta a internet: envia, sem duplicar
  await ctx.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await page.click('[data-ir="lista"]');
  await page.locator(`.item[data-id="${id}"] .status.enviada`).waitFor({ timeout: 20000 });
  await esperaTexto(page, `.item[data-id="${id}"] .status-extra`, /Aguardando a inspeção detectar/);
  await page.evaluate(() => Promise.all([Sync.executar('a'), Sync.executar('b')]));
  let e = await api('/api/exportar');
  assert.equal(e.eventos.filter((x) => x.id === id).length, 1);
  const ev = e.eventos.find((x) => x.id === id);
  assert.equal(ev.autor, '102');
  assert.equal(ev.data.tipo, 'GIRO');
  assert.equal(ev.data.horimetro, 1300);
  assert.equal(ev.data.obs, 'OS 123 – giro na oficina (teste)');
  assert.equal(await page.locator(`.item[data-id="${id}"] .btn-cancelar`).count(), 0, 'inspetor não cancela');
  await ctx.close();

  // ADMIN baixa do servidor e cancela o lançamento
  const adm = await aparelho('900', PIN_ADMIN);
  await adm.page.click('[data-ir="lista"]');
  await adm.page.click('#btn-baixar-todas');
  const it = adm.page.locator(`.item[data-id="${id}"]`);
  await it.locator('.btn-cancelar').click();
  await esperaTexto(adm.page, '#modal-titulo', /Cancelar lançamento/);
  await adm.page.fill('#motivo-cancel', 'frota errada');
  await adm.page.click('#modal-botoes .perigo');
  await it.locator('.status.cancelada').waitFor();
  const chave = `102__${id}`;
  for (let i = 0; i < 50 && !(await api('/api/exportar')).cancelamentos[chave]; i++) await new Promise((r) => setTimeout(r, 200));
  e = await api('/api/exportar');
  assert.equal(e.cancelamentos[chave].motivo_cancelamento, 'frota errada');
  assert.equal(e.cancelamentos[chave].frota, '9501');
  await adm.ctx.close();
});

/**
 * Inspeção de Rodantes – backend em Google Apps Script + Google Planilha.
 *
 * Abas (criadas por configurarPlanilha()): inspecoes, cancelamentos, inspetores, frotas.
 * Propriedades do script (Projeto → Configurações → Propriedades do script). NUNCA no código:
 *   TOKENS_APARELHO  tokens dos aparelhos, separados por vírgula
 *   TOKEN_AGENTE     token do sincronizar.py
 *
 * Operações (POST com corpo JSON em text/plain, ou GET com parâmetros):
 *   cadastro | inspecoes | eventos | cancelamento | status | inspetor | listar   (token de aparelho)
 *   exportar | marcar | publicar_cadastro                                (token do agente)
 * Resposta sempre JSON {ok:true,...} ou {ok:false, erro, codigo:'acesso'|'dados'}.
 */

var ABAS = {
  inspecoes: ['id', 'autor', 'frota', 'data', 'horimetro', 'status', 'recebido_em', 'processado_em', 'aparelho', 'json'],
  eventos: ['id', 'autor', 'frota', 'tipo', 'data', 'horimetro', 'obs', 'status', 'recebido_em', 'processado_em', 'aparelho', 'json'],
  cancelamentos: ['chave', 'id', 'autor', 'frota', 'data', 'cancelado_em', 'cancelado_por', 'motivo_cancelamento', 'sync', 'recebido_em', 'json'],
  inspetores: ['matricula', 'nome', 'perfil', 'sal', 'pin_hash', 'ativo', 'atualizado_em', 'atualizado_por'],
  frotas: ['frota', 'modelo', 'unidade', 'frente', 'ult_horimetro', 'ult_data', 'fase', 'prioridade', 'atualizado_em']
};
var CAMPOS_MEDIDA = ['elo_le', 'elo_ld', 'bucha_le', 'bucha_ld', 'passo_le', 'passo_ld',
  'rol_sup_le', 'rol_sup_ld', 'motriz_le', 'motriz_ld', 'guia_le', 'guia_ld', 'elevador_le', 'elevador_ld'];
(function () { ['le', 'ld'].forEach(function (l) { for (var i = 1; i <= 8; i++) CAMPOS_MEDIDA.push('rol_inf_' + l + i); }); })();
var MAX_LOTE = 500;

function ErroApi(msg, codigo) { var e = new Error(msg); e.codigo = codigo || 'dados'; return e; }

function agora() { return new Date().toISOString(); }

function resposta(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function doGet(e) { return tratar((e && e.parameter) || {}); }

function doPost(e) {
  var corpo;
  try { corpo = JSON.parse((e && e.postData && e.postData.contents) || '{}'); }
  catch (x) { return resposta({ ok: false, erro: 'JSON inválido', codigo: 'dados' }); }
  return tratar(corpo || {});
}

function tratar(p) {
  try {
    var op = String(p.op || '');
    var agente = tokenValido(p.token, 'TOKEN_AGENTE');
    var aparelho = agente || tokenValido(p.token, 'TOKENS_APARELHO');
    if (!aparelho) throw ErroApi('Token inválido.', 'acesso');
    var somenteAgente = { exportar: 1, marcar: 1, publicar_cadastro: 1 };
    if (somenteAgente[op] && !agente) throw ErroApi('Operação exclusiva do agente.', 'acesso');
    if (op === 'cadastro') return resposta(opCadastro());
    if (op === 'status') return resposta(opStatus(lista(p.ids), lista(p.chaves)));
    if (op === 'exportar') return resposta(opExportar());
    return resposta(comTrava(function () {
      switch (op) {
        case 'inspecoes': return opInspecoes(p.registros, String(p.aparelho || '').slice(0, 60));
        case 'eventos': return opInspecoes(p.registros, String(p.aparelho || '').slice(0, 60), 'eventos');
        case 'cancelamento': return opCancelamento(p.matricula, p.cancelamento);
        case 'inspetor': return opInspetor(p.matricula, p.inspetor);
        case 'listar': return opListar(p.matricula);
        case 'marcar': return opMarcar(p.processados, p.cancelamentos_ok);
        case 'publicar_cadastro': return opPublicarCadastro(p.frotas);
        default: throw ErroApi('Operação desconhecida: ' + op);
      }
    }));
  } catch (e) {
    return resposta({ ok: false, erro: e.message, codigo: e.codigo || 'dados' });
  }
}

function lista(v) {
  if (Array.isArray(v)) return v;
  if (typeof v === 'string' && v) { try { var j = JSON.parse(v); if (Array.isArray(j)) return j; } catch (e) { return v.split(','); } }
  return [];
}

function tokenValido(token, prop) {
  if (!token) return false;
  var cfg = PropertiesService.getScriptProperties().getProperty(prop) || '';
  return cfg.split(',').map(function (t) { return t.trim(); }).filter(String).some(function (t) {
    if (t.length !== String(token).length) return false;
    var dif = 0;
    for (var i = 0; i < t.length; i++) dif |= t.charCodeAt(i) ^ String(token).charCodeAt(i);
    return dif === 0;
  });
}

function comTrava(fn) {
  var trava = LockService.getScriptLock();
  if (!trava.tryLock(30000)) throw ErroApi('Servidor ocupado, tente de novo.', 'servidor');
  try { return fn(); } finally { trava.releaseLock(); }
}

/* ------------------------------------------------------------ planilha */
function planilha() {
  var id = PropertiesService.getScriptProperties().getProperty('PLANILHA_ID');
  var ss = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.getActiveSpreadsheet();
  if (!ss) throw ErroApi('Este script não está ligado a uma planilha. Crie-o pela planilha (Extensões → Apps Script) ' +
    'ou informe o ID da planilha na propriedade PLANILHA_ID.');
  return ss;
}

function aba(nome) {
  var ss = planilha(), sh = ss.getSheetByName(nome);
  if (!sh) {
    sh = ss.insertSheet(nome);
    sh.getRange(1, 1, sh.getMaxRows(), ABAS[nome].length).setNumberFormat('@');   // texto puro: matrícula "00123" e datas não viram número/data
    sh.getRange(1, 1, 1, ABAS[nome].length).setValues([ABAS[nome]]);
    sh.setFrozenRows(1);
  }
  return sh;
}

/** Executar uma vez pelo editor: cria as abas com os cabeçalhos. */
function configurarPlanilha() { Object.keys(ABAS).forEach(aba); }

function lerTabela(nome) {
  var sh = aba(nome), cab = ABAS[nome], n = sh.getLastRow();
  if (n < 2) return [];
  return sh.getRange(2, 1, n - 1, cab.length).getValues().map(function (l, i) {
    var o = { _linha: i + 2 };
    cab.forEach(function (c, j) { o[c] = l[j]; });
    return o;
  });
}

function linhaDe(nome, obj) { return ABAS[nome].map(function (c) { return obj[c] === undefined || obj[c] === null ? '' : obj[c]; }); }

function acrescentar(nome, objs) {
  if (!objs.length) return;
  var sh = aba(nome), ini = sh.getLastRow() + 1, falta = ini + objs.length - 1 - sh.getMaxRows();
  if (falta > 0) {   // a aba nasce com 1000 linhas: cria as que faltarem, em texto puro
    sh.insertRowsAfter(sh.getMaxRows(), falta + 500);
    sh.getRange(ini, 1, sh.getMaxRows() - ini + 1, ABAS[nome].length).setNumberFormat('@');
  }
  sh.getRange(ini, 1, objs.length, ABAS[nome].length).setValues(objs.map(function (o) { return linhaDe(nome, o); }));
}

function atualizarLinha(nome, linha, obj) {
  aba(nome).getRange(linha, 1, 1, ABAS[nome].length).setValues([linhaDe(nome, obj)]);
}

function texto(v) {
  if (v instanceof Date) return Utilities.formatDate(v, 'America/Sao_Paulo', 'yyyy-MM-dd');
  return v === null || v === undefined ? '' : String(v);
}

function ativo(v) { return !(v === false || v === 0 || v === '0' || String(v).toUpperCase() === 'FALSE' || String(v).toUpperCase() === 'NÃO'); }

function inspetores() {
  return lerTabela('inspetores').map(function (r) {
    return { matricula: texto(r.matricula), nome: texto(r.nome), perfil: texto(r.perfil) === 'ADMIN' ? 'ADMIN' : 'INSPETOR',
      sal: texto(r.sal), pin_hash: texto(r.pin_hash).toLowerCase(), ativo: ativo(r.ativo), _linha: r._linha };
  });
}

function inspetorAtivo(matricula) {
  return inspetores().filter(function (i) { return i.matricula === String(matricula || '') && i.ativo; })[0] || null;
}

function exigeAdmin(matricula) {
  var i = inspetorAtivo(matricula);
  if (!i || i.perfil !== 'ADMIN') throw ErroApi('Apenas o perfil ADMIN pode fazer isso.', 'dados');
  return i;
}

/* ------------------------------------------------------------ operações */
function opCadastro() {
  var frotas = lerTabela('frotas').filter(function (f) { return texto(f.frota); }).map(function (f) {
    return { frota: texto(f.frota), modelo: texto(f.modelo), unidade: texto(f.unidade), frente: texto(f.frente),
      ult_horimetro: f.ult_horimetro === '' ? null : Number(f.ult_horimetro), ult_data: texto(f.ult_data) || null,
      fase: texto(f.fase) === '2' ? '2' : '1', prioridade: texto(f.prioridade) };
  });
  var frentes = {};
  frotas.forEach(function (f) { if (f.frente) frentes[f.frente] = 1; });
  var insp = inspetores().map(function (i) { delete i._linha; return i; });
  return { ok: true, frotas: frotas, frentes: Object.keys(frentes).sort(), inspetores: insp,
    atualizado_em: PropertiesService.getScriptProperties().getProperty('CADASTRO_ATUALIZADO_EM') };
}

function validarInspecao(reg) {
  if (!reg || typeof reg !== 'object') return 'registro inválido';
  var id = reg.id, d = reg.data;
  if (typeof id !== 'string' || !id || id.length > 120) return 'id inválido';
  if (!d || typeof d !== 'object') return 'ficha ausente';
  if (d.id !== undefined && d.id !== null && d.id !== id) return 'id da ficha diferente do id do registro';
  if (d.criado_por !== undefined && String(d.criado_por) !== String(reg.autor)) return 'criado_por diferente do autor';
  if (!d.frota) return 'falta frota';
  if (typeof d.data !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(d.data)) return 'data inválida';
  if (typeof d.horimetro !== 'number' || !isFinite(d.horimetro)) return 'horímetro inválido';
  if (id.indexOf(d.frota + '_' + d.data + '_') !== 0) return 'id fora do padrão <frota>_<data>_<timestamp>';
  for (var i = 0; i < CAMPOS_MEDIDA.length; i++) {
    var v = d[CAMPOS_MEDIDA[i]];
    if (v !== null && v !== undefined && (typeof v !== 'number' || !isFinite(v))) return 'medida inválida em ' + CAMPOS_MEDIDA[i];
  }
  if (JSON.stringify(d).length > 20000) return 'ficha grande demais';
  return null;
}

/** Lançamento de giro/destruição feito pela equipe de rodantes. */
function validarEvento(reg) {
  if (!reg || typeof reg !== 'object') return 'registro inválido';
  var id = reg.id, d = reg.data;
  if (typeof id !== 'string' || !id || id.length > 120) return 'id inválido';
  if (!d || typeof d !== 'object') return 'evento sem dados';
  if (d.id !== undefined && d.id !== null && d.id !== id) return 'id do evento diferente do id do registro';
  if (d.criado_por !== undefined && String(d.criado_por) !== String(reg.autor)) return 'criado_por diferente do autor';
  if (d.tipo && d.tipo !== 'GIRO' && d.tipo !== 'DESTRUICAO') return 'tipo deve ser GIRO, DESTRUICAO ou vazio';   // informativo
  if (!d.frota) return 'falta frota';
  if (typeof d.data !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(d.data)) return 'data inválida';
  if (typeof d.horimetro !== 'number' || !isFinite(d.horimetro)) return 'horímetro inválido';
  if (id.indexOf('EV_' + d.frota + '_' + d.data + '_') !== 0) return 'id fora do padrão EV_<frota>_<data>_<timestamp>';
  if (JSON.stringify(d).length > 10000) return 'evento grande demais';
  return null;
}

/** Grava inspeções (padrão) ou eventos (tabela = 'eventos'). Upsert por id: reenvio não duplica. */
function opInspecoes(registros, aparelho, tabela) {
  tabela = tabela === 'eventos' ? 'eventos' : 'inspecoes';
  var validar = tabela === 'eventos' ? validarEvento : validarInspecao;
  if (!Array.isArray(registros)) throw ErroApi('registros ausentes');
  var existentes = {};
  lerTabela(tabela).forEach(function (r) { existentes[texto(r.id)] = texto(r.autor); });
  var autorizados = {};
  inspetores().forEach(function (i) { if (i.ativo) autorizados[i.matricula] = 1; });
  var aceitos = [], recusados = [], novos = [];
  registros.slice(0, MAX_LOTE).forEach(function (reg) {
    var id = reg && reg.id;
    var motivo = validar(reg);
    if (!motivo && !autorizados[String(reg.autor)]) motivo = 'inspetor não autorizado';
    if (motivo) { recusados.push({ id: id, motivo: motivo }); return; }
    if (existentes[id] !== undefined) {           // upsert por id: nunca duplica
      if (existentes[id] !== String(reg.autor)) recusados.push({ id: id, motivo: 'id já usado por outro autor' });
      else aceitos.push(id);
      return;
    }
    var d = JSON.parse(JSON.stringify(reg.data));
    d.id = id; d.status = 'PENDENTE';
    novos.push({ id: id, autor: String(reg.autor), frota: String(d.frota), tipo: d.tipo, data: d.data, horimetro: d.horimetro,
      obs: d.obs, status: 'PENDENTE', recebido_em: agora(), aparelho: aparelho, json: JSON.stringify(d) });
    existentes[id] = String(reg.autor);
    aceitos.push(id);
  });
  acrescentar(tabela, novos);
  return { ok: true, aceitos: aceitos, recusados: recusados };
}

function opCancelamento(matricula, c) {
  var admin = exigeAdmin(matricula);
  if (!c || typeof c !== 'object') throw ErroApi('cancelamento inválido');
  var id = String(c.id || ''), autor = String(c.autor || ''), motivo = String(c.motivo_cancelamento || '').trim();
  if (!id || !autor) throw ErroApi('cancelamento sem id/autor');
  if (motivo.length < 5) throw ErroApi('motivo do cancelamento obrigatório');
  if (String(c.cancelado_por) !== admin.matricula) throw ErroApi('cancelado_por diferente do usuário ADMIN');
  var chave = autor + '__' + id;
  var ja = lerTabela('cancelamentos').filter(function (r) { return texto(r.chave) === chave; })[0];
  if (ja) return { ok: true, chave: chave, cancelamento: JSON.parse(ja.json) };
  var achaId = function (r) { return texto(r.id) === id; };
  var insp = lerTabela('inspecoes').filter(achaId)[0] || lerTabela('eventos').filter(achaId)[0];
  var noDash = !!(insp && texto(insp.status) === 'PROCESSADO');
  var d = insp ? JSON.parse(insp.json) : {};
  var reg = {
    autor: autor, id: id, frota: String(d.frota || c.frota || ''), data: d.data || c.data || '',
    horimetro: d.horimetro !== undefined ? d.horimetro : (c.horimetro || 0),
    status_anterior: noDash ? 'PROCESSADO' : 'PENDENTE', estava_no_dashboard: noDash,
    cancelado_em: String(c.cancelado_em || agora()), cancelado_por: admin.matricula,
    motivo_cancelamento: motivo.slice(0, 1000), sync: 'PENDENTE'
  };
  acrescentar('cancelamentos', [{ chave: chave, id: id, autor: autor, frota: reg.frota, data: reg.data, cancelado_em: reg.cancelado_em,
    cancelado_por: reg.cancelado_por, motivo_cancelamento: reg.motivo_cancelamento, sync: 'PENDENTE', recebido_em: agora(), json: JSON.stringify(reg) }]);
  return { ok: true, chave: chave, cancelamento: reg };
}

function opInspetor(matricula, i) {
  var admin = exigeAdmin(matricula);
  if (!i || typeof i !== 'object') throw ErroApi('inspetor inválido');
  var m = String(i.matricula || '').trim();
  if (!/^[A-Za-z0-9._-]{1,30}$/.test(m)) throw ErroApi('matrícula inválida');
  var nome = String(i.nome || '').trim().slice(0, 120);
  if (!nome || (i.perfil !== 'INSPETOR' && i.perfil !== 'ADMIN')) throw ErroApi('nome/perfil inválidos');
  var hash = String(i.pin_hash || '').toLowerCase();
  if (!i.sal || !/^[0-9a-f]{64}$/.test(hash)) throw ErroApi('PIN (sal/hash) inválido');
  var at = ativo(i.ativo);
  if (m === admin.matricula && (!at || i.perfil !== 'ADMIN')) throw ErroApi('o ADMIN não pode se desativar nem tirar o próprio perfil');
  var obj = { matricula: m, nome: nome, perfil: i.perfil, sal: String(i.sal), pin_hash: hash, ativo: at,
    atualizado_em: agora(), atualizado_por: admin.matricula };
  var ex = inspetores().filter(function (x) { return x.matricula === m; })[0];
  if (ex) atualizarLinha('inspetores', ex._linha, obj); else acrescentar('inspetores', [obj]);
  PropertiesService.getScriptProperties().setProperty('CADASTRO_ATUALIZADO_EM', agora());
  return { ok: true, matricula: m };
}

function opStatus(ids, chaves) {
  var mi = {}, mc = {}, out = { ok: true, inspecoes: {}, cancelamentos: {} };
  lerTabela('inspecoes').forEach(function (r) { mi[texto(r.id)] = r; });
  lerTabela('eventos').forEach(function (r) { mi[texto(r.id)] = r; });
  lerTabela('cancelamentos').forEach(function (r) { mc[texto(r.chave)] = r; });
  ids.slice(0, 2000).forEach(function (id) {
    var r = mi[id]; if (r) out.inspecoes[id] = { status: texto(r.status), processado_em: texto(r.processado_em) || null };
  });
  chaves.slice(0, 2000).forEach(function (k) { var r = mc[k]; if (r) out.cancelamentos[k] = { sync: texto(r.sync) }; });
  return out;
}

/** Formato que o agente lê (leitura.json). */
function opExportar() {
  // Todos os cadastrados (inclusive desativados): a recusa de quem não está autorizado acontece na chegada;
  // o agente descarta inspeções de autor fora de `autorizados`, então desativar não pode apagar o histórico.
  var autorizados = inspetores().map(function (i) { return i.matricula; }).sort();
  var docs = lerTabela('inspecoes').map(function (r) {
    var d = JSON.parse(r.json);
    d.status = texto(r.status);
    if (texto(r.processado_em)) d.processado_em = texto(r.processado_em);
    return { id: texto(r.id), autor: texto(r.autor), data: d };
  });
  var canc = {};
  lerTabela('cancelamentos').forEach(function (r) { var c = JSON.parse(r.json); c.sync = texto(r.sync); canc[texto(r.chave)] = c; });
  var eventos = lerTabela('eventos').map(function (r) {
    var d = JSON.parse(r.json);
    d.status = texto(r.status);
    if (texto(r.processado_em)) d.processado_em = texto(r.processado_em);
    return { id: texto(r.id), autor: texto(r.autor), data: d };
  });
  return { autorizados: autorizados, docs: docs, cancelamentos: canc, eventos: eventos };
}

function opListar(matricula) {
  exigeAdmin(matricula);
  var e = opExportar();
  var comStatus = function (d) { d.status = d.data.status; d.processado_em = d.data.processado_em || null; return d; };
  return { ok: true, docs: e.docs.map(comStatus), cancelamentos: e.cancelamentos, eventos: e.eventos.map(comStatus) };
}

function opMarcar(processados, cancelamentosOk) {
  var ni = 0, nc = 0;
  var mi = {};
  ['inspecoes', 'eventos'].forEach(function (t) { lerTabela(t).forEach(function (r) { r._tabela = t; mi[texto(r.id)] = r; }); });
  lista(processados).forEach(function (p) {
    var id = typeof p === 'object' ? p.id : p, quando = (typeof p === 'object' && p.processado_em) || agora();
    var r = mi[id]; if (!r) return;
    var d = JSON.parse(r.json); d.status = 'PROCESSADO'; d.processado_em = quando;
    r.status = 'PROCESSADO'; r.processado_em = quando; r.json = JSON.stringify(d);
    atualizarLinha(r._tabela, r._linha, r); ni++;
  });
  var mc = {};
  lerTabela('cancelamentos').forEach(function (r) { mc[texto(r.chave)] = r; });
  lista(cancelamentosOk).forEach(function (k) {
    var r = mc[k]; if (!r) return;
    var c = JSON.parse(r.json); c.sync = 'OK'; r.sync = 'OK'; r.json = JSON.stringify(c);
    atualizarLinha('cancelamentos', r._linha, r); nc++;
  });
  return { ok: true, inspecoes: ni, cancelamentos: nc };
}

function opPublicarCadastro(frotas) {
  if (!Array.isArray(frotas)) throw ErroApi('frotas ausentes');
  var sh = aba('frotas');
  if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, ABAS.frotas.length).clearContent();
  var quando = agora();
  acrescentar('frotas', frotas.filter(function (f) { return f && f.frota; }).map(function (f) {
    return { frota: String(f.frota), modelo: f.modelo, unidade: f.unidade, frente: f.frente, ult_horimetro: f.ult_horimetro,
      ult_data: f.ult_data, fase: String(f.fase) === '2' ? '2' : '1', prioridade: f.prioridade, atualizado_em: quando };
  }));
  PropertiesService.getScriptProperties().setProperty('CADASTRO_ATUALIZADO_EM', quando);
  return { ok: true, frotas: frotas.length };
}

/* ------------------------------------------------------------ menu "Rodantes" na planilha */

/** Cria o menu ao abrir a planilha (recarregue a planilha depois de colar o código). */
function onOpen() {
  SpreadsheetApp.getUi().createMenu('Rodantes')
    .addItem('1. Preparar planilha', 'menuPrepararPlanilha')
    .addItem('2. Gerar tokens', 'menuGerarTokens')
    .addItem('3. Cadastrar ADMIN', 'menuCadastrarAdmin')
    .addSeparator()
    .addItem('Mostrar tokens', 'menuMostrarTokens')
    .addToUi();
}

function menuPrepararPlanilha() {
  configurarPlanilha();
  SpreadsheetApp.getUi().alert('Planilha preparada: abas inspecoes, cancelamentos, inspetores e frotas.');
}

function novoToken() {
  return (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
}

/** Gera TOKENS_APARELHO e TOKEN_AGENTE nas Propriedades do script. Pede confirmação antes de trocar. */
function menuGerarTokens() {
  var ui = SpreadsheetApp.getUi(), props = PropertiesService.getScriptProperties();
  if (props.getProperty('TOKENS_APARELHO') || props.getProperty('TOKEN_AGENTE')) {
    var r = ui.alert('Os tokens já existem', 'Trocar os tokens desliga os celulares e o agente até serem reconfigurados. Trocar mesmo assim?', ui.ButtonSet.YES_NO);
    if (r !== ui.Button.YES) return;
  }
  props.setProperties({ TOKENS_APARELHO: novoToken(), TOKEN_AGENTE: novoToken() });
  menuMostrarTokens();
}

function menuMostrarTokens() {
  var p = PropertiesService.getScriptProperties();
  SpreadsheetApp.getUi().alert('Tokens (guarde em local seguro; não mande por grupo de mensagens)',
    'TOKEN DOS CELULARES (digitar na configuração do app):\n' + (p.getProperty('TOKENS_APARELHO') || '(não gerado)') +
    '\n\nTOKEN DO AGENTE (variável RODANTES_TOKEN_AGENTE no PC do laudo):\n' + (p.getProperty('TOKEN_AGENTE') || '(não gerado)'),
    SpreadsheetApp.getUi().ButtonSet.OK);
}

function hashPin(sal, pin) {
  var bytes = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, sal + ':' + pin, Utilities.Charset.UTF_8);
  return bytes.map(function (b) { return ('0' + (b & 0xff).toString(16)).slice(-2); }).join('');
}

/** Pergunta matrícula, nome e PIN e grava o ADMIN (só sal e hash; o PIN não fica salvo). */
function menuCadastrarAdmin() {
  var ui = SpreadsheetApp.getUi();
  function perguntar(titulo, texto) {
    var r = ui.prompt(titulo, texto, ui.ButtonSet.OK_CANCEL);
    if (r.getSelectedButton() !== ui.Button.OK) throw ErroApi('Cancelado.');
    return String(r.getResponseText() || '').trim();
  }
  try {
    var m = perguntar('Cadastrar ADMIN (1/4)', 'Matrícula:');
    if (!/^[A-Za-z0-9._-]{1,30}$/.test(m)) throw ErroApi('Matrícula inválida.');
    var nome = perguntar('Cadastrar ADMIN (2/4)', 'Nome:');
    if (!nome) throw ErroApi('Informe o nome.');
    var pin = perguntar('Cadastrar ADMIN (3/4)', 'PIN (4 a 6 dígitos):');
    if (!/^\d{4,6}$/.test(pin)) throw ErroApi('O PIN tem de ter 4 a 6 dígitos.');
    if (perguntar('Cadastrar ADMIN (4/4)', 'Repita o PIN:') !== pin) throw ErroApi('Os PINs não conferem.');
    var sal = Utilities.getUuid().replace(/-/g, '');
    comTrava(function () {
      var ex = inspetores().filter(function (x) { return x.matricula === m; })[0];
      var obj = { matricula: m, nome: nome.slice(0, 120), perfil: 'ADMIN', sal: sal, pin_hash: hashPin(sal, pin), ativo: true,
        atualizado_em: agora(), atualizado_por: 'planilha' };
      if (ex) atualizarLinha('inspetores', ex._linha, obj); else acrescentar('inspetores', [obj]);
      PropertiesService.getScriptProperties().setProperty('CADASTRO_ATUALIZADO_EM', agora());
    });
    ui.alert('ADMIN ' + nome + ' (' + m + ') cadastrado. Entre no app com essa matrícula e PIN.');
  } catch (e) {
    ui.alert('Não cadastrado: ' + e.message);
  }
}


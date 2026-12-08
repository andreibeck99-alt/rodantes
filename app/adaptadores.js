/*
 * adaptadores.js — interface única com o backend central.
 *
 *   enviarInspecoes(registros, matricula)  -> {aceitos:[id], recusados:[{id, motivo}]}
 *   enviarEventos(registros, matricula)    -> idem, para os lançamentos de giro/destruição
 *   enviarCancelamento(cancelamento, matricula) -> {chave, cancelamento}
 *   baixarCadastro()                       -> {frotas, frentes, inspetores, atualizado_em}
 *   baixarStatus(ids, chaves)              -> {inspecoes:{id:{status, processado_em}}, cancelamentos:{chave:{sync}}}
 * Extras do ADMIN: salvarInspetor(inspetor, matricula), listarInspecoes(matricula)
 *
 * Implementações: 'apps_script' (Google Apps Script + Planilha) e 'api' (FastAPI + SQLite).
 */
(function (raiz) {
  'use strict';
  var TEMPO_LIMITE = 30000;

  function ErroBackend(msg, tipo, http) {
    var e = new Error(msg);
    e.tipo = tipo;        // 'rede' (tenta de novo) | 'acesso' (token/perfil) | 'dados' | 'servidor'
    e.http = http || 0;
    return e;
  }

  function buscar(url, opcoes, rotulo) {
    var ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, TEMPO_LIMITE) : null;
    if (ctl) opcoes.signal = ctl.signal;
    opcoes.cache = 'no-store';
    return fetch(url, opcoes).then(function (r) {
      return r.text().then(function (txt) {
        var corpo = null;
        try { corpo = txt ? JSON.parse(txt) : {}; } catch (e) { corpo = null; }
        if (!corpo) throw ErroBackend('Resposta inválida do servidor (HTTP ' + r.status + ')', 'servidor', r.status);
        if (r.status === 401 || corpo.codigo === 'acesso') {
          throw ErroBackend(corpo.erro || 'Acesso negado pelo servidor', 'acesso', r.status);
        }
        if (!r.ok || corpo.ok === false) {
          throw ErroBackend(corpo.erro || ('Erro do servidor (HTTP ' + r.status + ')'), r.status >= 500 ? 'servidor' : 'dados', r.status);
        }
        return corpo;
      });
    }, function (e) {
      throw ErroBackend('Sem conexão com o servidor' + (rotulo ? ' (' + rotulo + ')' : '') + ': ' + (e && e.message || e), 'rede');
    }).finally(function () { if (timer) clearTimeout(timer); });
  }

  /* ---------- Google Apps Script: um único endpoint /exec, operação no corpo ---------- */
  function AppsScript(cfg) {
    var url = cfg.endpoint, token = cfg.token, aparelho = cfg.aparelho || '';
    // text/plain evita o preflight CORS, que o Apps Script não responde.
    function post(op, corpo) {
      corpo = Object.assign({ op: op, token: token, aparelho: aparelho }, corpo);
      return buscar(url, { method: 'POST', headers: { 'Content-Type': 'text/plain;charset=utf-8' }, body: JSON.stringify(corpo), redirect: 'follow' }, 'envio ' + op);
    }
    function get(op, params) {
      var q = Object.assign({ op: op, token: token, aparelho: aparelho }, params || {});
      var qs = Object.keys(q).map(function (k) { return encodeURIComponent(k) + '=' + encodeURIComponent(q[k]); }).join('&');
      return buscar(url + (url.indexOf('?') >= 0 ? '&' : '?') + qs, { method: 'GET', redirect: 'follow' }, 'leitura ' + op);
    }
    return {
      tipo: 'apps_script',
      enviarInspecoes: function (registros, matricula) { return post('inspecoes', { matricula: matricula, registros: registros }); },
      enviarEventos: function (registros, matricula) { return post('eventos', { matricula: matricula, registros: registros }); },
      enviarCancelamento: function (c, matricula) { return post('cancelamento', { matricula: matricula, cancelamento: c }); },
      baixarCadastro: function () { return get('cadastro'); },
      baixarStatus: function (ids, chaves) { return post('status', { ids: ids || [], chaves: chaves || [] }); },
      salvarInspetor: function (insp, matricula) { return post('inspetor', { matricula: matricula, inspetor: insp }); },
      listarInspecoes: function (matricula) { return post('listar', { matricula: matricula }); }
    };
  }

  /* ---------- API Python (FastAPI + SQLite): REST com token no cabeçalho ---------- */
  function ApiPython(cfg) {
    var base = String(cfg.endpoint || '').replace(/\/+$/, '');
    function h() {
      return { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + cfg.token, 'X-Aparelho': cfg.aparelho || '' };
    }
    function post(caminho, corpo) { return buscar(base + caminho, { method: 'POST', headers: h(), body: JSON.stringify(corpo) }, 'envio ' + caminho); }
    function get(caminho) { return buscar(base + caminho, { method: 'GET', headers: h() }, 'leitura ' + caminho); }
    return {
      tipo: 'api',
      enviarInspecoes: function (registros, matricula) { return post('/api/inspecoes', { matricula: matricula, registros: registros }); },
      enviarEventos: function (registros, matricula) { return post('/api/eventos', { matricula: matricula, registros: registros }); },
      enviarCancelamento: function (c, matricula) { return post('/api/cancelamentos', { matricula: matricula, cancelamento: c }); },
      baixarCadastro: function () { return get('/api/cadastro'); },
      baixarStatus: function (ids, chaves) { return post('/api/status', { ids: ids || [], chaves: chaves || [] }); },
      salvarInspetor: function (insp, matricula) { return post('/api/inspetores', { matricula: matricula, inspetor: insp }); },
      listarInspecoes: function (matricula) { return get('/api/inspecoes?matricula=' + encodeURIComponent(matricula)); }
    };
  }

  raiz.Adaptadores = {
    criar: function (cfg) {
      if (!cfg || !cfg.endpoint || !cfg.token) return null;
      return cfg.backend === 'api' ? ApiPython(cfg) : AppsScript(cfg);
    },
    ErroBackend: ErroBackend
  };
})(typeof self !== 'undefined' ? self : this);

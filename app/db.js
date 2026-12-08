/* db.js — IndexedDB (página e service worker). Nenhum dado vai para localStorage. */
(function (raiz) {
  'use strict';
  var NOME = 'rodantes', VERSAO = 2;   // v2: store eventos
  var STORES = {
    inspecoes: 'id',          // {id, autor, data:{ficha}, estado:'LOCAL'|'ENVIADA'|'PROCESSADA', ...}
    eventos: 'id',            // giro/destruição: {id, autor, data:{tipo, frota, data, horimetro, obs...}, estado}
    fila_envio: 'id',         // {id, tipo:'inspecao'|'cancelamento'|'inspetor', ref, tentativas, ultimo_erro, criado_em}
    cadastro: 'chave',        // frotas | frentes | inspetores | meta
    cancelamentos: 'chave',   // "<matricula>__<id>" -> registro do contrato
    config: 'chave'           // endpoint, token, backend, aparelho, sessao, tema, ultimo_envio...
  };
  var conexao = null;

  function abrir() {
    if (conexao) return conexao;
    conexao = new Promise(function (ok, erro) {
      var req = indexedDB.open(NOME, VERSAO);
      req.onupgradeneeded = function () {
        var db = req.result;
        Object.keys(STORES).forEach(function (s) {
          if (!db.objectStoreNames.contains(s)) db.createObjectStore(s, { keyPath: STORES[s] });
        });
      };
      req.onsuccess = function () {
        var db = req.result;
        db.onversionchange = function () { db.close(); conexao = null; };
        ok(db);
      };
      req.onerror = function () { conexao = null; erro(req.error); };
    });
    return conexao;
  }

  function tx(stores, modo, fn) {
    return abrir().then(function (db) {
      return new Promise(function (ok, erro) {
        var t = db.transaction(stores, modo), resultado;
        Promise.resolve(fn(t)).then(function (r) { resultado = r; }, erro);
        t.oncomplete = function () { ok(resultado); };
        t.onerror = function () { erro(t.error); };
        t.onabort = function () { erro(t.error || new Error('transação abortada')); };
      });
    });
  }

  function req(r) {
    return new Promise(function (ok, erro) { r.onsuccess = function () { ok(r.result); }; r.onerror = function () { erro(r.error); }; });
  }

  var DB = {
    get: function (store, chave) { return tx([store], 'readonly', function (t) { return req(t.objectStore(store).get(chave)); }); },
    todos: function (store) { return tx([store], 'readonly', function (t) { return req(t.objectStore(store).getAll()); }); },
    put: function (store, valor) { return tx([store], 'readwrite', function (t) { return req(t.objectStore(store).put(valor)); }); },
    del: function (store, chave) { return tx([store], 'readwrite', function (t) { return req(t.objectStore(store).delete(chave)); }); },
    contar: function (store) { return tx([store], 'readonly', function (t) { return req(t.objectStore(store).count()); }); },
    /** Grava vários registros em stores diferentes numa transação só: [[store, valor], ...]. */
    putVarios: function (pares) {
      var stores = pares.map(function (p) { return p[0]; }).filter(function (s, i, a) { return a.indexOf(s) === i; });
      return tx(stores, 'readwrite', function (t) {
        return Promise.all(pares.map(function (p) { return req(t.objectStore(p[0]).put(p[1])); }));
      });
    },
    /** Insere só se não existir (inspeções são imutáveis). Devolve true se inseriu. */
    inserirSeNovo: function (store, valor, extras) {
      var stores = [store].concat((extras || []).map(function (p) { return p[0]; }));
      return tx(stores, 'readwrite', function (t) {
        var s = t.objectStore(store);
        return req(s.get(valor[s.keyPath])).then(function (existe) {
          if (existe) return false;
          s.put(valor);
          (extras || []).forEach(function (p) { t.objectStore(p[0]).put(p[1]); });
          return true;
        });
      });
    },
    cfg: function (chave, padrao) {
      return DB.get('config', chave).then(function (r) { return r === undefined ? padrao : r.valor; });
    },
    setCfg: function (chave, valor) { return DB.put('config', { chave: chave, valor: valor }); },
    cad: function (chave, padrao) {
      return DB.get('cadastro', chave).then(function (r) { return r === undefined ? padrao : r.valor; });
    },
    setCad: function (chave, valor) { return DB.put('cadastro', { chave: chave, valor: valor }); }
  };

  raiz.DB = DB;
})(typeof self !== 'undefined' ? self : this);

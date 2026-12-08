/*
 * sync.js — envia a fila e atualiza cadastro e status. Roda na página e no service worker.
 * Reenvio idempotente: o id da inspeção é gerado no aparelho e o servidor faz upsert por id.
 */
(function (raiz) {
  'use strict';
  var DB = raiz.DB, Adaptadores = raiz.Adaptadores;
  var LOTE = 50;
  var rodando = null;

  function agora() { return new Date().toISOString(); }

  function avisar(msg) {
    try { var bc = new BroadcastChannel('rodantes'); bc.postMessage(msg); bc.close(); } catch (e) { /* sem BroadcastChannel */ }
  }

  function configBackend() {
    return Promise.all(['endpoint', 'token', 'backend', 'aparelho'].map(function (k) { return DB.cfg(k, ''); }))
      .then(function (v) { return { endpoint: v[0], token: v[1], backend: v[2] || 'apps_script', aparelho: v[3] }; });
  }

  function comTrava(fn) {
    if (typeof navigator !== 'undefined' && navigator.locks && navigator.locks.request) {
      return navigator.locks.request('rodantes-sync', { ifAvailable: true }, function (trava) {
        return trava ? fn() : { pulou: 'em_andamento' };
      });
    }
    if (rodando) return rodando;
    rodando = Promise.resolve().then(fn).finally(function () { rodando = null; });
    return rodando;
  }

  function enviarInspetores(ad, fila, res) {
    var itens = fila.filter(function (f) { return f.tipo === 'inspetor'; });
    return itens.reduce(function (p, item) {
      return p.then(function () {
        return ad.salvarInspetor(item.inspetor, item.por).then(function () {
          res.enviados++;
          return DB.del('fila_envio', item.id);
        }, function (e) { return tratarErro(e, item, res); });
      });
    }, Promise.resolve());
  }

  var INSPECAO = { tipo: 'inspecao', store: 'inspecoes', enviar: 'enviarInspecoes' };
  var EVENTO = { tipo: 'evento', store: 'eventos', enviar: 'enviarEventos' };

  function enviarInspecoes(ad, fila, res, cfg) {
    cfg = cfg || INSPECAO;
    var itens = fila.filter(function (f) { return f.tipo === cfg.tipo; });
    var lotes = [];
    for (var i = 0; i < itens.length; i += LOTE) lotes.push(itens.slice(i, i + LOTE));
    return lotes.reduce(function (p, lote) {
      return p.then(function () {
        return Promise.all(lote.map(function (f) { return DB.get(cfg.store, f.ref); })).then(function (regs) {
          var envio = regs.filter(Boolean).map(function (r) { return { id: r.id, autor: r.autor, data: r.data }; });
          if (!envio.length) return Promise.all(lote.map(function (f) { return DB.del('fila_envio', f.id); }));
          return ad[cfg.enviar](envio, envio[0].autor).then(function (resp) {
            var aceitos = resp.aceitos || [], recusados = resp.recusados || [];
            var mapaRec = {};
            recusados.forEach(function (r) { mapaRec[r.id] = r.motivo || 'Recusada pelo servidor'; });
            var pares = [];
            regs.filter(Boolean).forEach(function (r) {
              if (aceitos.indexOf(r.id) >= 0) {
                if (r.estado === 'LOCAL') { r.estado = 'ENVIADA'; r.enviado_em = agora(); }
                res.enviados++;
              } else if (mapaRec[r.id]) {
                r.estado = 'RECUSADA'; r.motivo_recusa = mapaRec[r.id]; res.recusados++;
              } else return;
              pares.push([cfg.store, r]);
            });
            return DB.putVarios(pares).then(function () {
              return Promise.all(lote.filter(function (f) {
                return aceitos.indexOf(f.ref) >= 0 || mapaRec[f.ref];
              }).map(function (f) { return DB.del('fila_envio', f.id); }));
            });
          }, function (e) { return tratarErroLote(e, lote, res); });
        });
      });
    }, Promise.resolve());
  }

  function enviarCancelamentos(ad, fila, res) {
    var itens = fila.filter(function (f) { return f.tipo === 'cancelamento'; });
    return itens.reduce(function (p, item) {
      return p.then(function () {
        return DB.get('cancelamentos', item.ref).then(function (c) {
          if (!c) return DB.del('fila_envio', item.id);
          var envio = Object.assign({}, c); delete envio.chave; delete envio._enviado_em; delete envio._recusa;
          return ad.enviarCancelamento(envio, c.cancelado_por).then(function (resp) {
            var srv = resp.cancelamento || {};
            if (srv.status_anterior) c.status_anterior = srv.status_anterior;
            if (typeof srv.estava_no_dashboard === 'boolean') c.estava_no_dashboard = srv.estava_no_dashboard;
            if (srv.sync) c.sync = srv.sync;
            c._enviado_em = agora();
            res.enviados++;
            return DB.putVarios([['cancelamentos', c]]).then(function () { return DB.del('fila_envio', item.id); });
          }, function (e) {
            if (e.tipo === 'dados') { c._recusa = e.message; return DB.put('cancelamentos', c).then(function () { return tratarErro(e, item, res); }); }
            return tratarErro(e, item, res);
          });
        });
      });
    }, Promise.resolve());
  }

  function tratarErro(e, item, res) {
    if (e.tipo === 'rede') throw e;                     // sem rede: para tudo e tenta depois
    item.tentativas = (item.tentativas || 0) + 1;
    item.ultimo_erro = e.message;
    res.erros.push(e.message);
    if (e.tipo === 'acesso') throw e;                   // token errado: não adianta seguir
    if (e.tipo === 'dados') { res.recusados++; return DB.del('fila_envio', item.id); }
    return DB.put('fila_envio', item);
  }

  function tratarErroLote(e, lote, res) {
    if (e.tipo === 'rede' || e.tipo === 'acesso') { if (e.tipo === 'acesso') res.erros.push(e.message); throw e; }
    res.erros.push(e.message);
    return Promise.all(lote.map(function (f) {
      f.tentativas = (f.tentativas || 0) + 1; f.ultimo_erro = e.message; return DB.put('fila_envio', f);
    }));
  }

  function baixarCadastro(ad) {
    return ad.baixarCadastro().then(function (c) {
      var pares = [
        ['cadastro', { chave: 'frotas', valor: c.frotas || [] }],
        ['cadastro', { chave: 'frentes', valor: c.frentes || [] }],
        ['cadastro', { chave: 'inspetores', valor: c.inspetores || [] }],
        ['cadastro', { chave: 'meta', valor: { atualizado_em: agora(), servidor_em: c.atualizado_em || null } }]
      ];
      return DB.putVarios(pares);
    });
  }

  function baixarStatus(ad) {
    return Promise.all([DB.todos('inspecoes'), DB.todos('cancelamentos'), DB.todos('eventos')]).then(function (r) {
      var ids = r[0].concat(r[2]).filter(function (i) { return i.estado === 'ENVIADA'; }).map(function (i) { return i.id; });
      var chaves = r[1].filter(function (c) { return c._enviado_em && c.sync !== 'OK'; }).map(function (c) { return c.chave; });
      if (!ids.length && !chaves.length) return;
      return ad.baixarStatus(ids, chaves).then(function (st) {
        var pares = [];
        [['inspecoes', r[0]], ['eventos', r[2]]].forEach(function (par) {
          par[1].forEach(function (i) {
            var s = st.inspecoes && st.inspecoes[i.id];   // o servidor responde inspeções e eventos no mesmo mapa
            if (s && s.status === 'PROCESSADO' && i.estado !== 'PROCESSADA') {
              i.estado = 'PROCESSADA'; i.processado_em = s.processado_em || agora(); pares.push([par[0], i]);
            }
          });
        });
        r[1].forEach(function (c) {
          var s = st.cancelamentos && st.cancelamentos[c.chave];
          if (s && s.sync && s.sync !== c.sync) { c.sync = s.sync; pares.push(['cancelamentos', c]); }
        });
        if (pares.length) return DB.putVarios(pares);
      });
    });
  }

  /** Sincroniza tudo. Nunca lança: devolve um resumo. */
  function executar(motivo) {
    return comTrava(function () {
      var res = { motivo: motivo || '', enviados: 0, recusados: 0, erros: [], ok: false };
      return configBackend().then(function (cfg) {
        var ad = Adaptadores.criar(cfg);
        if (!ad) { res.pulou = 'sem_config'; return res; }
        avisar({ tipo: 'sync-inicio' });
        return DB.todos('fila_envio').then(function (fila) {
          fila.sort(function (a, b) { return String(a.criado_em).localeCompare(String(b.criado_em)); });
          return enviarInspetores(ad, fila, res)
            .then(function () { return enviarInspecoes(ad, fila, res); })
            .then(function () { return enviarInspecoes(ad, fila, res, EVENTO); })
            .then(function () { return enviarCancelamentos(ad, fila, res); });
        })
          .then(function () { return baixarCadastro(ad); })
          .then(function () { return baixarStatus(ad); })
          .then(function () {
            res.ok = res.erros.length === 0;
            var p = [DB.setCfg('ultima_sync', agora()), DB.setCfg('ultimo_erro', res.erros[0] || '')];
            if (res.enviados) p.push(DB.setCfg('ultimo_envio', agora()));
            return Promise.all(p);
          }, function (e) {
            res.erros.push(e.message); res.tipoErro = e.tipo;
            var p = [DB.setCfg('ultimo_erro', e.message)];
            if (res.enviados) p.push(DB.setCfg('ultimo_envio', agora()));
            return Promise.all(p);
          })
          .then(function () { avisar({ tipo: 'sync-fim', res: res }); return res; });
      });
    }).catch(function (e) { return { ok: false, erros: [String(e && e.message || e)] }; });
  }

  raiz.Sync = { executar: executar, baixarCadastro: baixarCadastro, configBackend: configBackend };
})(typeof self !== 'undefined' ? self : this);

/* auth.js — login local por matrícula + PIN, validado contra a lista de autorizados no IndexedDB. */
(function (raiz) {
  'use strict';
  var DB = raiz.DB;
  var DURACAO_SESSAO_H = 12, MAX_TENTATIVAS = 5, BLOQUEIO_S = 60;

  function hex(buf) {
    return Array.prototype.map.call(new Uint8Array(buf), function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }

  /** pin_hash = SHA-256( sal + ":" + pin ) em hexadecimal (mesma regra no servidor e nas ferramentas). */
  function hashPin(sal, pin) {
    return crypto.subtle.digest('SHA-256', new TextEncoder().encode(sal + ':' + pin)).then(hex);
  }

  function novoSal() {
    var b = new Uint8Array(16); crypto.getRandomValues(b); return hex(b.buffer);
  }

  function pinValido(pin) { return /^\d{4,6}$/.test(String(pin || '')); }

  function normMatricula(m) { return String(m || '').trim(); }

  function inspetores() { return DB.cad('inspetores', []); }

  function buscarInspetor(matricula) {
    matricula = normMatricula(matricula);
    return inspetores().then(function (l) {
      return l.filter(function (i) { return String(i.matricula) === matricula; })[0] || null;
    });
  }

  function entrar(matricula, pin) {
    matricula = normMatricula(matricula);
    return DB.cfg('bloqueio_login', null).then(function (b) {
      var agora = Date.now();
      if (b && b.ate > agora) {
        throw new Error('Muitas tentativas. Aguarde ' + Math.ceil((b.ate - agora) / 1000) + ' s.');
      }
      if (!matricula) throw new Error('Informe a matrícula.');
      if (!pinValido(pin)) throw new Error('O PIN tem de 4 a 6 dígitos.');
      return buscarInspetor(matricula).then(function (insp) {
        if (!insp) throw new Error('Matrícula não autorizada neste aparelho. Peça ao responsável o cadastro e sincronize.');
        if (insp.ativo === false || insp.ativo === 0 || insp.ativo === 'NÃO') throw new Error('Inspetor desativado. Fale com o responsável.');
        return hashPin(insp.sal, pin).then(function (h) {
          if (h !== String(insp.pin_hash).toLowerCase()) {
            var n = (b && b.n || 0) + 1;
            return DB.setCfg('bloqueio_login', n >= MAX_TENTATIVAS ? { n: 0, ate: agora + BLOQUEIO_S * 1000 } : { n: n, ate: 0 })
              .then(function () { throw new Error('PIN incorreto.'); });
          }
          var s = { matricula: insp.matricula, nome: insp.nome, perfil: insp.perfil === 'ADMIN' ? 'ADMIN' : 'INSPETOR',
            inicio: new Date().toISOString(), expira: agora + DURACAO_SESSAO_H * 3600 * 1000 };
          return Promise.all([DB.setCfg('sessao', s), DB.setCfg('bloqueio_login', null)]).then(function () { return s; });
        });
      });
    });
  }

  /** Sessão atual, revalidada contra o cadastro (desativado ou removido perde o acesso). */
  function sessao() {
    return DB.cfg('sessao', null).then(function (s) {
      if (!s || s.expira < Date.now()) return null;
      return buscarInspetor(s.matricula).then(function (i) {
        if (!i || i.ativo === false || i.ativo === 0) return DB.setCfg('sessao', null).then(function () { return null; });
        s.perfil = i.perfil === 'ADMIN' ? 'ADMIN' : 'INSPETOR'; s.nome = i.nome;
        return s;
      });
    });
  }

  function sair() { return DB.setCfg('sessao', null); }

  raiz.Auth = { hashPin: hashPin, novoSal: novoSal, pinValido: pinValido, entrar: entrar, sessao: sessao, sair: sair,
    inspetores: inspetores, buscarInspetor: buscarInspetor };
})(typeof self !== 'undefined' ? self : this);

/* app.js — telas e fluxo do PWA "Inspeção de Rodantes". */
(function () {
  'use strict';
  var VERSAO_APP = 'v1.2.2';   // manter igual a VERSAO em sw.js
  var ITM = window.ITM, DB = window.DB, Sync = window.Sync, Auth = window.Auth, V = window.Validacao, Adaptadores = window.Adaptadores;

  var $ = function (s, el) { return (el || document).querySelector(s); };
  var $$ = function (s, el) { return Array.prototype.slice.call((el || document).querySelectorAll(s)); };
  var estado = { sessao: null, frotas: [], frentes: [], filtro: 'todas', eventoInstalar: null, ultimaAtualizacao: 0 };

  /* ---------------- utilidades ---------------- */
  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function hoje() {
    var d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
    return d.toISOString().slice(0, 10);
  }
  function fmt(n, casas) { return n === null || n === undefined || n === '' ? '—' : V.fmt(n, casas); }
  function dataHora(iso) {
    if (!iso) return '—';
    var d = new Date(iso);
    if (isNaN(d)) return '—';
    return d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' }) + ' ' +
      d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
  }
  function toast(msg, ms) {
    var t = $('#toast'); t.textContent = msg; t.hidden = false;
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.hidden = true; }, ms || 3500);
  }
  function msg(sel, texto, erro) { var m = $(sel); m.textContent = texto || ''; m.classList.toggle('erro', !!erro); }

  /** Modal genérico. botoes: [{rotulo, valor, classe}] -> Promise(valor) */
  function modal(titulo, corpoHtml, botoes) {
    var dlg = $('#modal');
    $('#modal-titulo').textContent = titulo;
    $('#modal-corpo').innerHTML = corpoHtml;
    var caixa = $('#modal-botoes'); caixa.innerHTML = '';
    return new Promise(function (ok) {
      botoes.forEach(function (b) {
        var el = document.createElement('button');
        el.type = 'button'; el.className = 'btn ' + (b.classe || ''); el.textContent = b.rotulo;
        el.addEventListener('click', function () {
          if (b.antes && b.antes() === false) return;
          dlg.close(); ok(b.valor);
        });
        caixa.appendChild(el);
      });
      dlg.oncancel = function () { ok(null); };
      if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
    });
  }

  /* ---------------- tema ---------------- */
  function aplicarTema(t) {
    if (t === 'claro' || t === 'escuro') document.documentElement.setAttribute('data-tema', t);
    else document.documentElement.removeAttribute('data-tema');
    var escuro = t === 'escuro' || (t !== 'claro' && window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches);
    $('meta[name="theme-color"]').setAttribute('content', escuro ? '#262626' : '#FFC000');
  }
  function trocarTema() {
    DB.cfg('tema', 'auto').then(function (t) {
      var prox = { auto: 'claro', claro: 'escuro', escuro: 'auto' }[t] || 'auto';
      aplicarTema(prox); toast('Tema: ' + { auto: 'automático', claro: 'claro', escuro: 'escuro' }[prox]);
      return DB.setCfg('tema', prox);
    });
  }

  /* ---------------- faixa de status ---------------- */
  function atualizarFaixa() {
    return Promise.all([DB.contar('fila_envio'), DB.cfg('ultimo_envio', ''), DB.cad('meta', null), DB.cfg('ultimo_erro', '')]).then(function (r) {
      var on = navigator.onLine !== false;
      var rede = $('#faixa-rede');
      rede.textContent = on ? 'Online' : 'Offline'; rede.className = 'chip ' + (on ? 'online' : 'offline');
      var fila = $('#faixa-fila');
      fila.textContent = 'Fila: ' + r[0]; fila.className = 'chip' + (r[0] ? ' fila-cheia' : '');
      fila.setAttribute('data-qtd', r[0]);
      $('#faixa-envio').textContent = 'Último envio: ' + dataHora(r[1]);
      $('#faixa-cadastro').textContent = 'Cadastro: ' + dataHora(r[2] && r[2].atualizado_em);
      var av = $('#aviso-erro-sync');
      av.hidden = !(r[3] && on);
      av.textContent = r[3] ? 'Falha na última sincronização: ' + r[3] : '';
    });
  }

  /* ---------------- sincronização ---------------- */
  function pedirBackgroundSync() {
    if (!('serviceWorker' in navigator)) return Promise.resolve(false);
    return navigator.serviceWorker.ready.then(function (reg) {
      if (reg.sync && reg.sync.register) return reg.sync.register('enviar-fila').then(function () { return true; }, function () { return false; });
      return false;
    }).catch(function () { return false; });
  }

  function sincronizar(motivo, manual) {
    if (navigator.onLine === false) {
      if (manual) toast('Sem internet. A inspeção fica guardada e vai sozinha quando voltar o sinal.');
      return atualizarFaixa();
    }
    return Sync.executar(motivo).then(function (r) {
      if (manual) {
        if (r.pulou === 'sem_config') toast('Servidor não configurado. Fale com o responsável.');
        else if (r.pulou === 'em_andamento') toast('Sincronização em andamento…');
        else if (r.ok) toast(r.enviados ? 'Enviado(s): ' + r.enviados : 'Tudo em dia.');
        else toast('Falha: ' + (r.erros[0] || 'erro desconhecido'), 6000);
      }
      return carregarCadastro().then(atualizarFaixa).then(function () { if (telaAtual() === 'lista') renderLista(); });
    });
  }

  /* ---------------- cadastro ---------------- */
  function carregarCadastro() {
    return Promise.all([DB.cad('frotas', []), DB.cad('frentes', [])]).then(function (r) {
      estado.frotas = r[0] || [];
      var fr = (r[1] || []).map(String);
      estado.frotas.forEach(function (f) { if (f.frente && fr.indexOf(String(f.frente)) < 0) fr.push(String(f.frente)); });
      estado.frentes = fr.sort(function (a, b) { return a.localeCompare(b, 'pt-BR', { numeric: true }); });
    });
  }
  function frotaPor(codigo) { return estado.frotas.filter(function (f) { return String(f.frota) === String(codigo); })[0] || null; }

  /** Última inspeção da frota: cadastro sincronizado + inspeções locais (não canceladas, não recusadas). */
  function ultimaInspecao(codigo) {
    return Promise.all([DB.todos('inspecoes'), DB.todos('cancelamentos')]).then(function (r) {
      var canc = {}; r[1].forEach(function (c) { canc[c.id] = true; });
      var cands = [];
      var f = frotaPor(codigo);
      // aceita os nomes do cadastro publicado (ult_data/ult_horimetro) e do cadastro_app.json do agente (data/horimetro)
      var fData = f && (f.ult_data || f.data), fHor = f && (f.ult_horimetro !== undefined && f.ult_horimetro !== null ? f.ult_horimetro : f.horimetro);
      if (fData) cands.push({ data: String(fData).slice(0, 10), horimetro: ITM.numero(fHor), origem: 'cadastro' });
      r[0].forEach(function (i) {
        if (String(i.data.frota) !== String(codigo) || canc[i.id] || i.estado === 'RECUSADA') return;
        cands.push({ data: i.data.data, horimetro: ITM.numero(i.data.horimetro), origem: 'aparelho' });
      });
      cands.sort(function (a, b) { return a.data === b.data ? (b.horimetro || 0) - (a.horimetro || 0) : (a.data < b.data ? 1 : -1); });
      return cands[0] || null;
    });
  }

  /**
   * Fase atual da frota ('1' ou '2'): a do cadastro, corrigida pela última intervenção lançada neste aparelho
   * (não cancelada, ainda não processada) com data igual ou posterior à última inspeção do cadastro.
   * A intervenção vale mesmo sem a inspeção confirmar.
   */
  function faseAtual(codigo) {
    var f = frotaPor(codigo);
    var fase = f && String(f.fase) === '2' ? '2' : '1';
    var desde = f && (f.ult_data || f.data) ? String(f.ult_data || f.data).slice(0, 10) : '';
    return Promise.all([DB.todos('eventos'), DB.todos('cancelamentos')]).then(function (r) {
      var canc = {}; r[1].forEach(function (c) { canc[c.id] = true; });
      var evs = r[0].filter(function (e) {
        return String(e.data.frota) === String(codigo) && !canc[e.id] && e.estado !== 'RECUSADA' && e.estado !== 'PROCESSADA' &&
          e.data.data >= desde && (e.data.tipo === 'GIRO' || e.data.tipo === 'DESTRUICAO');
      }).sort(function (a, b) { return (a.data.data + a.data.criado_em).localeCompare(b.data.data + b.data.criado_em); });
      if (evs.length) fase = evs[evs.length - 1].data.tipo === 'GIRO' ? '2' : '1';
      return fase;
    });
  }

  function opcoesFrotaHtml() {
    var grupos = {};
    estado.frotas.forEach(function (f) { var u = f.unidade || 'Sem unidade'; (grupos[u] = grupos[u] || []).push(f); });
    return '<option value="">— escolha —</option>' + Object.keys(grupos).sort().map(function (u) {
      return '<optgroup label="' + esc(u) + '">' + grupos[u].sort(function (a, b) {
        return String(a.frota).localeCompare(String(b.frota), 'pt-BR', { numeric: true });
      }).map(function (f) { return '<option value="' + esc(f.frota) + '">' + esc(f.frota) + ' · ' + esc(f.modelo) + '</option>'; }).join('') + '</optgroup>';
    }).join('');
  }

  /* ---------------- lançamento de giro / destruição ---------------- */
  function telaEvento() {
    mostrar('evento');
    return carregarCadastro().then(function () {
      var f = $('#form-evento');
      f.reset();
      f.elements.frota.innerHTML = opcoesFrotaHtml();
      f.elements.data.value = hoje(); f.elements.data.max = hoje();
      $('#e-info').textContent = '';
      $$('#form-evento .invalido').forEach(function (el) { el.classList.remove('invalido'); });
    });
  }

  function infoEvento() {
    var cod = $('#e-frota').value, f = frotaPor(cod), info = $('#e-info');
    if (!f) { info.textContent = ''; return; }
    Promise.all([faseAtual(cod), ultimaInspecao(cod)]).then(function (r) {
      var u = r[1];
      info.textContent = f.modelo + ' · ' + (f.unidade || '—') + ' · agora: ' + (r[0] === '2' ? '2ª vida (girada)' : '1ª vida') +
        ' · última inspeção: ' + (u ? V.dataBR(u.data) + ', ' + fmt(u.horimetro) + ' h' : 'sem registro');
    });
  }

  function onSalvarEvento(ev) {
    ev.preventDefault();
    var f = ev.target, btn = $('#btn-salvar-evento');
    if (btn.disabled) return;
    var t = f.querySelector('input[name="tipo"]:checked');
    var v = { tipo: t ? t.value : '', frota: f.elements.frota.value, data: f.elements.data.value, horimetro: f.elements.horimetro.value.trim(), obs: f.elements.obs.value.trim() };
    var frota = frotaPor(v.frota);
    $$('#form-evento .invalido').forEach(function (el) { el.classList.remove('invalido'); });
    btn.disabled = true;
    var liberar = function () { btn.disabled = false; };
    Promise.all([faseAtual(v.frota), ultimaInspecao(v.frota)]).then(function (r) {
      var res = V.validarEvento(v, { hoje: hoje(), fase: r[0], ultima: r[1] });
      if (v.frota && !frota) res.erros.unshift({ campo: 'frota', msg: 'Frota fora do cadastro.' });
      if (res.erros.length) {
        res.erros.forEach(function (e) { var el = $('#e-' + e.campo); if (el) el.classList.add('invalido'); });
        return modal('Corrija antes de salvar', '<ul>' + res.erros.map(function (e) { return '<li>' + esc(e.msg) + '</li>'; }).join('') + '</ul>',
          [{ rotulo: 'Corrigir', valor: 'ok', classe: 'primario' }]);
      }
      var rotulo = v.tipo === 'GIRO' ? 'GIRO' : v.tipo === 'DESTRUICAO' ? 'DESTRUIÇÃO' : 'INTERVENÇÃO';
      var resumo = '<p><b>' + rotulo + '</b> · frota <b>' + esc(v.frota) + '</b> · ' + V.dataBR(v.data) + ' · ' + fmt(ITM.horimetro(v.horimetro)) + ' h</p>';
      var pergunta = res.avisos.length
        ? modal('Confira os avisos', resumo + '<ul id="lista-avisos-evento">' + res.avisos.map(function (a) { return '<li>' + esc(a.msg) + '</li>'; }).join('') + '</ul>',
          [{ rotulo: 'Corrigir', valor: false, classe: 'secundario' }, { rotulo: 'Salvar mesmo assim', valor: true, classe: 'primario' }])
        : modal('Confirmar lançamento', resumo + '<p>Vale já na próxima atualização do dashboard. Se a inspeção detectar o giro/troca, vale o tipo da inspeção com esta data e este horímetro.</p>',
          [{ rotulo: 'Voltar', valor: false, classe: 'secundario' }, { rotulo: 'Salvar', valor: true, classe: 'primario' }]);
      return pergunta.then(function (ok) {
        if (!ok) return;
        return salvarEvento(v, frota, res.avisos.length).then(function (reg) {
          toast(rotulo + ' da frota ' + reg.data.frota + ' guardado no aparelho.');
          ir('lista');
          pedirBackgroundSync().then(function () { return sincronizar('evento'); });
        });
      });
    }).catch(function (e) { modal('Erro ao salvar', '<p>' + esc(e.message) + '</p>', [{ rotulo: 'OK', valor: 1, classe: 'primario' }]); })
      .then(liberar, liberar);
  }

  function salvarEvento(v, frota, nAvisos) {
    var s = estado.sessao, agoraIso = new Date().toISOString();
    var id = 'EV_' + v.frota + '_' + v.data + '_' + Date.now();
    var data = {
      id: id, tipo: v.tipo, frota: v.frota, data: v.data, horimetro: ITM.horimetro(v.horimetro), obs: v.obs,
      modelo: frota.modelo, unidade: frota.unidade || '', frente: frota.frente || '', avisos: nAvisos,
      status: 'PENDENTE', criado_em: agoraIso, criado_por: s.matricula, criado_por_nome: s.nome, origem: 'PWA'
    };
    var reg = { id: id, autor: s.matricula, data: data, estado: 'LOCAL', criado_em: agoraIso };
    var fila = { id: 'evento:' + id, tipo: 'evento', ref: id, tentativas: 0, criado_em: agoraIso };
    return DB.inserirSeNovo('eventos', reg, [['fila_envio', fila]]).then(function (novo) {
      if (!novo) throw new Error('Já existe um lançamento com este id.');
      return atualizarFaixa().then(function () { return reg; });
    });
  }

  /* ---------------- navegação ---------------- */
  function telaAtual() { var t = $('.tela:not([hidden])'); return t ? t.id.replace('tela-', '') : ''; }
  function mostrar(nome) {
    $$('.tela').forEach(function (t) { t.hidden = t.id !== 'tela-' + nome; });
    window.scrollTo(0, 0);
  }
  function ir(destino) { if (location.hash !== '#' + destino) location.hash = destino; else rota(); }

  function rota() {
    return Promise.all([Auth.inspetores(), Auth.sessao()]).then(function (r) {
      var temCadastro = r[0] && r[0].length > 0;
      estado.sessao = r[1];
      var alvo = (location.hash || '#inicio').slice(1);
      atualizarUsuario();
      if (!temCadastro) return telaSetup();
      if (alvo === 'setup' && !estado.sessao) return telaSetup();
      if (!estado.sessao) { mostrar('login'); setTimeout(function () { $('#login-matricula').focus(); }, 50); return; }
      var admin = estado.sessao.perfil === 'ADMIN';
      if (alvo === 'ficha') return telaFicha();
      if (alvo === 'evento') return telaEvento();
      if (alvo === 'lista') { estado.filtro = admin ? 'todas' : 'minhas'; return telaLista(); }
      if (alvo === 'lista-todas' && admin) { estado.filtro = 'todas'; return telaLista(); }
      if (alvo === 'admin' && admin) return telaAdmin();
      return telaInicio();
    });
  }

  function atualizarUsuario() {
    var s = estado.sessao;
    $('#usuario-topo').textContent = s ? s.nome + ' · ' + s.matricula + (s.perfil === 'ADMIN' ? ' · ADMIN' : '') : 'Clealco – Clementina e Queiroz';
  }

  /* ---------------- setup e login ---------------- */
  function telaSetup() {
    mostrar('setup');
    return Promise.all([DB.cfg('backend', 'apps_script'), DB.cfg('endpoint', '')]).then(function (v) {
      var f = $('#form-setup'); f.backend.value = v[0]; f.endpoint.value = v[1];
    });
  }

  function onSetup(ev) {
    ev.preventDefault();
    var f = ev.target;
    var cfg = { backend: f.backend.value, endpoint: f.endpoint.value.trim(), token: f.token.value.trim() };
    msg('#msg-setup', 'Baixando cadastro…');
    return DB.cfg('aparelho', '').then(function (ap) {
      cfg.aparelho = ap;
      var ad = Adaptadores.criar(cfg);
      if (!ad) throw new Error('Preencha endereço e token.');
      return Sync.baixarCadastro(ad);
    }).then(function () { return Auth.inspetores(); }).then(function (l) {
      if (!l.length) throw new Error('O servidor não tem inspetores cadastrados.');
      return Promise.all([DB.setCfg('backend', cfg.backend), DB.setCfg('endpoint', cfg.endpoint), DB.setCfg('token', cfg.token)]);
    }).then(function () {
      f.token.value = ''; msg('#msg-setup', '');
      toast('Cadastro baixado. Faça o login.');
      return carregarCadastro().then(atualizarFaixa).then(function () { ir('inicio'); });
    }).catch(function (e) { msg('#msg-setup', e.message, true); });
  }

  function onLogin(ev) {
    ev.preventDefault();
    var f = ev.target;
    msg('#msg-login', '');
    Auth.entrar(f.matricula.value, f.pin.value).then(function (s) {
      f.pin.value = ''; estado.sessao = s;
      toast('Olá, ' + s.nome + '!');
      ir('inicio');
      sincronizar('login');
    }, function (e) { f.pin.value = ''; msg('#msg-login', e.message, true); });
  }

  /* ---------------- início ---------------- */
  function telaInicio() {
    mostrar('inicio');
    var admin = estado.sessao.perfil === 'ADMIN';
    $('#btn-admin').hidden = !admin;
    $('#btn-lista').textContent = admin ? 'Todas as inspeções' : 'Minhas inspeções';
    $('#btn-instalar').hidden = !estado.eventoInstalar;
    var ios = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    var instalado = (window.matchMedia && matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
    $('#dica-ios').hidden = !(ios && !instalado);
    DB.cfg('aparelho', '').then(function (a) { $('#versao').textContent = 'Versão ' + VERSAO_APP + ' · aparelho ' + a; });
  }

  /* ---------------- ficha ---------------- */
  function campoMedida(nome, rotulo) {
    return '<div class="celula"><div class="medida"><input name="' + nome + '" id="c-' + nome + '" inputmode="decimal" enterkeyhint="next" aria-label="' + esc(rotulo) +
      ' (mm)" aria-describedby="f-' + nome + '"><span class="selo" data-selo="' + nome + '" aria-live="polite"></span></div>' +
      '<span class="faixa-itm" id="f-' + nome + '" data-faixa="' + nome + '"></span></div>';
  }
  function linhaMedida(rotulo, base) {
    return '<span class="rot">' + rotulo + '</span>' + campoMedida(base + '_le', rotulo + ' LE') + campoMedida(base + '_ld', rotulo + ' LD');
  }

  /* ---------- mínimo e máximo da tabela ITM embaixo de cada campo ---------- */
  function mm(n) { return Number(n).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 }); }

  function atualizarFaixas(modelo) {
    $$('#form-ficha [data-faixa]').forEach(function (el) {
      var f = modelo ? ITM.faixaTabela(modelo, ITM.componenteDoCampo(el.getAttribute('data-faixa'))) : null;
      el.textContent = f ? 'mín\u00a0' + mm(f.min) + ' · máx\u00a0' + mm(f.max) : '';
    });
  }

  function montarFicha() {
    var grupos = {};
    estado.frotas.forEach(function (f) { var u = f.unidade || 'Sem unidade'; (grupos[u] = grupos[u] || []).push(f); });
    var opcoesFrota = '<option value="">— escolha —</option>' + Object.keys(grupos).sort().map(function (u) {
      return '<optgroup label="' + esc(u) + '">' + grupos[u].sort(function (a, b) {
        return String(a.frota).localeCompare(String(b.frota), 'pt-BR', { numeric: true });
      }).map(function (f) {
        return '<option value="' + esc(f.frota) + '">' + esc(f.frota) + ' · ' + esc(f.modelo) + '</option>';
      }).join('') + '</optgroup>';
    }).join('');
    var opcoesFrente = '<option value="">—</option>' + estado.frentes.map(function (f) { return '<option>' + esc(f) + '</option>'; }).join('');
    var roletes = '';
    for (var i = 1; i <= 8; i++) roletes += '<span class="rot">' + i + '</span>' + campoMedida('rol_inf_le' + i, 'Rolete inferior LE ' + i) + campoMedida('rol_inf_ld' + i, 'Rolete inferior LD ' + i);

    $('#form-ficha').innerHTML =
      '<fieldset><legend>Identificação</legend>' +
        '<label>Frota<select name="frota" id="c-frota" required>' + opcoesFrota + '</select></label>' +
        '<p class="info-frota" id="info-frota"></p>' +
        '<div class="dupla">' +
          '<label>Data<input type="date" name="data" id="c-data" required></label>' +
          '<label>Horímetro (h)<input name="horimetro" id="c-horimetro" inputmode="decimal" required></label>' +
        '</div>' +
        '<label>Frente<select name="frente" id="c-frente">' + opcoesFrente + '</select></label>' +
        '<label>Inspetor<input name="inspetor" id="c-inspetor"></label>' +
        '<div><strong>Corrente girada?</strong><div class="opcoes" role="radiogroup" aria-label="Corrente girada">' +
          '<label><input type="radio" name="girada" value="NÃO" checked><span>NÃO</span></label>' +
          '<label><input type="radio" name="girada" value="SIM"><span>SIM</span></label>' +
        '</div></div>' +
      '</fieldset>' +
      '<fieldset><legend>Corrente (mm)</legend><div class="grade-medidas">' +
        '<span></span><span class="cab">LE</span><span class="cab">LD</span>' +
        linhaMedida('Elo', 'elo') + linhaMedida('Bucha', 'bucha') + linhaMedida('Passo', 'passo') +
      '</div><p class="dica" id="dica-passo" hidden>CH950 não tem tabela ITM de passo.</p></fieldset>' +
      '<fieldset><legend>Roletes inferiores (mm)</legend><div class="grade-medidas">' +
        '<span></span><span class="cab">LE</span><span class="cab">LD</span>' + roletes +
      '</div></fieldset>' +
      '<fieldset><legend>Outros (mm)</legend><div class="grade-medidas">' +
        '<span></span><span class="cab">LE</span><span class="cab">LD</span>' +
        linhaMedida('Rolete sup.', 'rol_sup') + linhaMedida('Roda motriz', 'motriz') + linhaMedida('Roda guia', 'guia') +
      '</div></fieldset>' +
      '<fieldset><legend>Elevador (mm)</legend><div class="grade-medidas">' +
        '<span></span><span class="cab">LE</span><span class="cab">LD</span>' +
        '<span class="rot">Corrente</span>' + campoMedida('elevador_le', 'Corrente do elevador LE') + campoMedida('elevador_ld', 'Corrente do elevador LD') +
        '</div>' +
        '<label class="obs-elevador">Observação do elevador<textarea name="obs_elevador" id="c-obs_elevador" rows="2" ' +
          'placeholder="Ex.: falta ferramenta, corrente soltando no rodízio…"></textarea></label>' +
      '</fieldset>' +
      '<fieldset><legend>Observação</legend><textarea name="obs" id="c-obs" rows="3" placeholder="Ex.: horímetro trocado, rolete com vazamento…"></textarea></fieldset>' +
      '<div class="previa" id="previa" aria-live="polite"></div>';
  }

  function valoresFicha() {
    var f = $('#form-ficha'), v = {};
    ['frota', 'data', 'horimetro', 'frente', 'inspetor', 'obs', 'obs_elevador'].forEach(function (k) { v[k] = f.elements[k].value.trim(); });
    ITM.CAMPOS_ELEVADOR.forEach(function (c) { v[c] = f.elements[c].value.trim(); });
    var g = f.querySelector('input[name="girada"]:checked'); v.girada = g ? g.value : 'NÃO';
    ITM.CAMPOS.forEach(function (c) { var el = f.elements[c]; v[c] = el && !el.disabled ? el.value.trim() : ''; });
    return v;
  }

  function faseFicha(v) {
    if (v.girada === 'SIM') return 2;
    return 1;
  }

  function atualizarSelo(campo, modelo) {
    var el = $('#c-' + campo), selo = $('[data-selo="' + campo + '"]');
    if (!el || !selo) return;
    var c = ITM.componenteDoCampo(campo);
    var p = modelo && !el.disabled ? ITM.pctDesgaste(modelo, c, el.value) : null;
    selo.className = 'selo ' + ITM.corSelo(p) + (p !== null && ITM.foraDaFaixa(modelo, c, el.value) ? ' fora' : '');
    selo.textContent = p === null ? '' : fmt(Math.round(p), 0) + '%';
    el.classList.toggle('invalido', el.value.trim() !== '' && ITM.numero(el.value) === null);
  }

  function atualizarPrevia() {
    var v = valoresFicha(), f = frotaPor(v.frota), modelo = f && f.modelo;
    var caixa = $('#previa');
    var botao = '<button class="btn primario" type="submit" id="btn-salvar">Salvar</button>';
    if (!modelo) { caixa.innerHTML = '<div class="previa-linha"><div class="previa-info"><small>Escolha a frota para ver o % de desgaste.</small></div>' + botao + '</div>'; return; }
    var p = ITM.previa(modelo, v, faseFicha(v));
    var cor = p.indice === null ? '' : ITM.corSelo(p.indice);
    var detalhe = p.componentes.map(function (c) {
      return c.nome + ' ' + fmt(c.pct, 0) + '% ÷ ' + c.limite + '% = ' + fmt(c.indice, 0);
    }).join(' · ');
    caixa.innerHTML =
      '<div class="previa-linha"><div class="previa-info">' +
        '<div class="indice"><span class="rotulo-fase">Índice ' + (p.fase === 2 ? '2ª vida (troca)' : '1ª vida (giro)') + '</span>' +
        '<span class="valor ' + cor + '" id="previa-indice">' + (p.indice === null ? '—' : fmt(p.indice, 0)) + '</span>' +
        (p.governaNome ? '<span class="governa">governa <b id="previa-governa">' + p.governaNome + '</b></span>' : '') + '</div>' +
        (detalhe ? '<small class="detalhe">' + detalhe + '</small>' : '<small>Lance elo, bucha' + (ITM.temTabela(modelo, 'passo') ? ' ou passo' : '') + ' para calcular o índice.</small>') +
        (p.pior ? '<small>Pior rolete/motriz/sup.: <b>' + esc(p.pior.nome) + ' – ' + fmt(p.pior.pct, 0) + '%</b></small>' : '') +
      '</div>' + botao + '</div>';
  }

  function aoTrocarFrota() {
    var cod = $('#c-frota').value, f = frotaPor(cod), modelo = f && f.modelo;
    var semPasso = modelo && !ITM.temTabela(modelo, 'passo');
    ['passo_le', 'passo_ld'].forEach(function (c) { var el = $('#c-' + c); el.disabled = !!semPasso; if (semPasso) el.value = ''; });
    $('#dica-passo').hidden = !semPasso;
    if (f && f.frente) $('#c-frente').value = String(f.frente);
    if (f) {
      var sim = String(f.fase) === '2';
      $$('input[name="girada"]').forEach(function (r) { r.checked = r.value === (sim ? 'SIM' : 'NÃO'); });
      faseAtual(cod).then(function (fase) {   // intervenção lançada no aparelho e ainda não processada
        if ($('#c-frota').value !== cod || fase === (sim ? '2' : '1')) return;
        $$('input[name="girada"]').forEach(function (r) { r.checked = r.value === (fase === '2' ? 'SIM' : 'NÃO'); });
        atualizarPrevia();
      });
    }
    var info = $('#info-frota');
    if (!f) { info.textContent = ''; }
    else {
      info.textContent = modelo + ' · ' + (f.unidade || '—') + ' · fase ' + (f.fase || '1') + (f.prioridade ? ' · prioridade ' + f.prioridade : '') + ' · última: carregando…';
      ultimaInspecao(cod).then(function (u) {
        info.textContent = modelo + ' · ' + (f.unidade || '—') + ' · fase ' + (f.fase || '1') + (f.prioridade ? ' · prioridade ' + f.prioridade : '') +
          ' · última: ' + (u ? V.dataBR(u.data) + ', ' + fmt(u.horimetro) + ' h' : 'sem registro');
      });
    }
    ITM.CAMPOS.forEach(function (c) { atualizarSelo(c, modelo); });
    atualizarFaixas(modelo);
    atualizarPrevia();
  }

  function telaFicha() {
    mostrar('ficha');
    return carregarCadastro().then(function () {
      montarFicha();
      var f = $('#form-ficha');
      f.elements.data.value = hoje(); f.elements.data.max = hoje();
      f.elements.inspetor.value = estado.sessao.nome;
      aoTrocarFrota();
      f.elements.frota.addEventListener('change', aoTrocarFrota);
      f.addEventListener('input', function (e) {
        var n = e.target.name;
        if (n && ITM.CAMPOS.indexOf(n) >= 0) { var fr = frotaPor(f.elements.frota.value); atualizarSelo(n, fr && fr.modelo); }
        if (n === 'horimetro') e.target.classList.toggle('invalido', e.target.value.trim() !== '' && ITM.horimetro(e.target.value) === null);
        atualizarPrevia();
      });
      f.addEventListener('change', function (e) { if (e.target.name === 'girada') atualizarPrevia(); });
      f.addEventListener('submit', onSalvar);
      setTimeout(function () { f.elements.frota.focus(); }, 50);
    });
  }

  function onSalvar(ev) {
    ev.preventDefault();
    var btn = $('#btn-salvar'); if (btn && btn.disabled) return;
    var v = valoresFicha(), f = frotaPor(v.frota), modelo = f && f.modelo;
    $$('#form-ficha .invalido').forEach(function (el) { el.classList.remove('invalido'); });
    if (btn) btn.disabled = true;
    var liberar = function () { var b = $('#btn-salvar'); if (b) b.disabled = false; };
    ultimaInspecao(v.frota).then(function (ultima) {
      var r = V.validar(v, { modelo: modelo, hoje: hoje(), ultima: ultima });
      if (v.frota && !f) r.erros.unshift({ campo: 'frota', msg: 'Frota fora do cadastro.' });
      if (r.erros.length) {
        r.erros.forEach(function (e) { var el = $('#c-' + e.campo); if (el) el.classList.add('invalido'); });
        return modal('Corrija antes de salvar', '<ul>' + r.erros.map(function (e) { return '<li>' + esc(e.msg) + '</li>'; }).join('') + '</ul>',
          [{ rotulo: 'Corrigir', valor: 'ok', classe: 'primario' }]).then(function () {
          var el = $('#c-' + r.erros[0].campo); if (el) el.focus();
        });
      }
      var seguir = r.avisos.length
        ? modal('Confira os avisos', '<ul id="lista-avisos">' + r.avisos.map(function (a) { return '<li>' + esc(a.msg) + '</li>'; }).join('') + '</ul>',
          [{ rotulo: 'Corrigir', valor: false, classe: 'secundario' }, { rotulo: 'Salvar mesmo assim', valor: true, classe: 'primario' }])
        : Promise.resolve(true);
      return seguir.then(function (ok) {
        if (!ok) { var a = r.avisos[0] && $('#c-' + r.avisos[0].campo); if (a) a.focus(); return; }
        return salvarInspecao(v, f, r.avisos.length).then(function (reg) {
          toast('Inspeção guardada no aparelho (' + reg.data.frota + ').');
          ir('lista');
          pedirBackgroundSync().then(function () { return sincronizar('salvar'); });
        });
      });
    }).catch(function (e) { modal('Erro ao salvar', '<p>' + esc(e.message) + '</p>', [{ rotulo: 'OK', valor: 1, classe: 'primario' }]); })
      .then(liberar, liberar);
  }

  function salvarInspecao(v, frota, nAvisos) {
    var s = estado.sessao, agoraIso = new Date().toISOString();
    var id = v.frota + '_' + v.data + '_' + Date.now();
    var p = ITM.previa(frota.modelo, v, faseFicha(v));
    var data = {
      id: id, frota: v.frota, data: v.data, horimetro: ITM.horimetro(v.horimetro),
      frente: v.frente, inspetor: v.inspetor || s.nome, girada: v.girada === 'SIM' ? 'SIM' : 'NÃO', obs: v.obs
    };
    ITM.CAMPOS.forEach(function (c) { data[c] = ITM.numero(v[c]); });
    ITM.CAMPOS_ELEVADOR.forEach(function (c) { data[c] = ITM.numero(v[c]); });
    data.obs_elevador = v.obs_elevador;
    if (!ITM.temTabela(frota.modelo, 'passo')) { data.passo_le = null; data.passo_ld = null; }
    data.modelo = frota.modelo; data.unidade = frota.unidade || '';
    data.indice_previa = p.indice; data.avisos = nAvisos; data.status = 'PENDENTE';
    data.criado_em = agoraIso; data.criado_por = s.matricula; data.origem = 'PWA';
    var reg = { id: id, autor: s.matricula, data: data, estado: 'LOCAL', criado_em: agoraIso };
    var fila = { id: 'inspecao:' + id, tipo: 'inspecao', ref: id, tentativas: 0, criado_em: agoraIso };
    return DB.inserirSeNovo('inspecoes', reg, [['fila_envio', fila]]).then(function (novo) {
      if (!novo) throw new Error('Já existe uma inspeção com este id.');
      return atualizarFaixa().then(function () { return reg; });
    });
  }

  /* ---------------- lista ---------------- */
  function telaLista() {
    mostrar('lista');
    var admin = estado.sessao.perfil === 'ADMIN';
    $('#filtros-lista').hidden = !admin;
    $$('#filtros-lista [data-filtro]').forEach(function (b) { b.classList.toggle('ativo', b.getAttribute('data-filtro') === estado.filtro); });
    $('#titulo-lista').textContent = admin && estado.filtro === 'todas' ? 'Todas as inspeções' : 'Minhas inspeções';
    return renderLista();
  }

  function statusDe(i, c) {
    if (c) {
      var dash = c.estava_no_dashboard || i.estado === 'PROCESSADA';
      var extra = dash ? (c.sync === 'OK' ? 'Removida do dashboard.' : 'Sai do dashboard na próxima atualização.') : '';
      return { classe: 'cancelada', rotulo: 'Cancelada', extra: 'Motivo: ' + c.motivo_cancelamento + ' — por ' + c.cancelado_por + ' em ' + dataHora(c.cancelado_em) +
        (c._enviado_em ? '' : ' (cancelamento ainda no aparelho)') + (extra ? '. ' + extra : '') + (c._recusa ? ' Recusado pelo servidor: ' + c._recusa : '') };
    }
    switch (i.estado) {
      case 'LOCAL': return { classe: 'local', rotulo: 'Guardada no aparelho', extra: 'Ainda não enviada.' };
      case 'ENVIADA': return { classe: 'enviada', rotulo: 'Enviada', extra: 'Aguardando o agente' + (i.enviado_em ? ' · enviada ' + dataHora(i.enviado_em) : '') + '.' };
      case 'PROCESSADA': return { classe: 'processada', rotulo: 'Processada', extra: 'Já no dashboard' + (i.processado_em ? ' · ' + dataHora(i.processado_em) : '') + '.' };
      case 'RECUSADA': return { classe: 'recusada', rotulo: 'Recusada', extra: i.motivo_recusa || 'Recusada pelo servidor.' };
      default: return { classe: '', rotulo: i.estado, extra: '' };
    }
  }

  function renderLista() {
    var s = estado.sessao, admin = s.perfil === 'ADMIN';
    return Promise.all([DB.todos('inspecoes'), DB.todos('cancelamentos'), DB.todos('eventos')]).then(function (r) {
      var canc = {}; r[1].forEach(function (c) { canc[c.id] = c; });
      r[2].forEach(function (e) { e._evento = true; });
      var itens = r[0].concat(r[2]).filter(function (i) { return estado.filtro === 'todas' && admin ? true : i.autor === s.matricula; })
        .sort(function (a, b) { return String(b.data.criado_em || b.criado_em).localeCompare(String(a.data.criado_em || a.criado_em)); });
      var caixa = $('#lista');
      if (!itens.length) { caixa.innerHTML = '<p class="vazio">Nenhum lançamento neste aparelho.</p>'; return; }
      caixa.innerHTML = itens.map(function (i) {
        var d = i.data, c = canc[i.id], st = statusDe(i, c);
        if (i._evento) {
          if (!c && i.estado === 'ENVIADA') st.extra = 'Enviada: vale na próxima atualização do dashboard.';
          if (!c && i.estado === 'PROCESSADA') st.extra = 'Aplicada no dashboard.';
          if (!c && i.estado === 'PROCESSADA') st.rotulo = 'Aplicada';
          return '<article class="item evento ' + (c ? 'cancelada' : '') + '" data-id="' + esc(i.id) + '">' +
            '<div class="linha1"><span>⟲ ' + (d.tipo === 'GIRO' ? 'GIRO' : d.tipo === 'DESTRUICAO' ? 'DESTRUIÇÃO' : 'INTERVENÇÃO') + ' · Frota ' + esc(d.frota) + '</span>' +
              '<span class="status ' + st.classe + '">' + st.rotulo + '</span></div>' +
            '<div class="linha2">' + V.dataBR(d.data) + ' · ' + fmt(d.horimetro) + ' h · ' + esc(d.criado_por_nome || d.criado_por) +
              (d.avisos ? ' · ' + d.avisos + ' aviso(s)' : '') + '</div>' +
            '<div class="linha2 status-extra">' + esc(st.extra) + '</div>' +
            (d.obs ? '<div class="linha2">Obs.: ' + esc(d.obs) + '</div>' : '') +
            (admin && !c && i.estado !== 'RECUSADA' ? '<button class="btn perigo pequeno btn-cancelar" type="button" data-id="' + esc(i.id) + '">Cancelar lançamento</button>' : '') +
          '</article>';
        }
        var medidas = ITM.CAMPOS.filter(function (k) { return d[k] !== null && d[k] !== undefined && d[k] !== ''; }).map(function (k) {
          var p = ITM.pctDesgaste(d.modelo, ITM.componenteDoCampo(k), d[k]);
          return '<dt>' + esc(ITM.rotuloCampo(k)) + '</dt><dd>' + fmt(d[k], 2) + ' mm' + (p !== null ? ' · ' + fmt(Math.round(p), 0) + '%' : '') + '</dd>';
        }).join('');
        return '<article class="item ' + (c ? 'cancelada' : '') + '" data-id="' + esc(i.id) + '">' +
          '<div class="linha1"><span>Frota ' + esc(d.frota) + ' · ' + esc(d.modelo) + '</span><span class="status ' + st.classe + '">' + st.rotulo + '</span></div>' +
          '<div class="linha2">' + V.dataBR(d.data) + ' · ' + fmt(d.horimetro) + ' h · índice ' + fmt(d.indice_previa, 0) + ' · ' + esc(d.inspetor) +
            (d.girada === 'SIM' ? ' · girada' : '') + (d.avisos ? ' · ' + d.avisos + ' aviso(s)' : '') + '</div>' +
          '<div class="linha2 status-extra">' + esc(st.extra) + '</div>' +
          '<details><summary>Ver medidas</summary><dl>' +
            '<dt>Unidade</dt><dd>' + esc(d.unidade) + '</dd><dt>Frente</dt><dd>' + esc(d.frente || '—') + '</dd>' + medidas +
            ITM.CAMPOS_ELEVADOR.filter(function (k) { return d[k] !== null && d[k] !== undefined && d[k] !== ''; }).map(function (k) {
              return '<dt>Elevador ' + k.slice(-2).toUpperCase() + '</dt><dd>' + fmt(d[k], 2) + ' mm</dd>';
            }).join('') +
            (d.obs_elevador ? '<dt>Obs. elevador</dt><dd>' + esc(d.obs_elevador) + '</dd>' : '') +
            (d.obs ? '<dt>Obs.</dt><dd>' + esc(d.obs) + '</dd>' : '') + '<dt>Id</dt><dd>' + esc(i.id) + '</dd>' +
          '</dl></details>' +
          (admin && !c && i.estado !== 'RECUSADA' ? '<button class="btn perigo pequeno btn-cancelar" type="button" data-id="' + esc(i.id) + '">Cancelar inspeção</button>' : '') +
        '</article>';
      }).join('');
    });
  }

  function cancelarInspecao(id) {
    var s = estado.sessao;
    if (!s || s.perfil !== 'ADMIN') return toast('Só o responsável (ADMIN) pode cancelar.');
    DB.get('inspecoes', id).then(function (i) { return i || DB.get('eventos', id); }).then(function (i) {
      if (!i) return;
      var d = i.data, evento = id.indexOf('EV_') === 0;
      var oque = evento ? 'lançamento de intervenção' : 'inspeção';
      return modal(evento ? 'Cancelar lançamento' : 'Cancelar inspeção',
        '<p>' + (evento ? '<b>' + (d.tipo === 'GIRO' ? 'GIRO' : d.tipo === 'DESTRUICAO' ? 'DESTRUIÇÃO' : 'INTERVENÇÃO') + '</b> · ' : '') + 'Frota <b>' + esc(d.frota) + '</b> · ' + V.dataBR(d.data) + ' · ' +
          fmt(d.horimetro) + ' h · ' + esc(d.inspetor || d.criado_por_nome || d.criado_por) + '</p>' +
        '<p>Nada é apagado: fica registrado quem cancelou, quando e o motivo.' + (i.estado === 'PROCESSADA' ? ' <b>Este ' + oque + ' já está no dashboard e sai na próxima atualização.</b>' : '') + '</p>' +
        '<label>Motivo do cancelamento<textarea id="motivo-cancel" rows="3" required></textarea></label><p class="msg erro" id="msg-cancel"></p>',
        [{ rotulo: 'Voltar', valor: null, classe: 'secundario' },
          { rotulo: evento ? 'Cancelar lançamento' : 'Cancelar inspeção', classe: 'perigo', valor: 'sim', antes: function () {
            var m = $('#motivo-cancel').value.trim();
            if (m.length < 5) { $('#msg-cancel').textContent = 'Escreva o motivo (mínimo 5 letras).'; return false; }
            cancelarInspecao.motivo = m;
          } }]).then(function (r) {
        if (r !== 'sim') return;
        var agora = new Date().toISOString(), chave = i.autor + '__' + i.id;
        var c = {
          chave: chave, autor: i.autor, id: i.id, frota: d.frota, data: d.data, horimetro: d.horimetro,
          status_anterior: i.estado === 'PROCESSADA' ? 'PROCESSADO' : 'PENDENTE', estava_no_dashboard: i.estado === 'PROCESSADA',
          cancelado_em: agora, cancelado_por: s.matricula, motivo_cancelamento: cancelarInspecao.motivo, sync: 'PENDENTE'
        };
        var fila = { id: 'cancelamento:' + chave, tipo: 'cancelamento', ref: chave, tentativas: 0, criado_em: agora };
        return DB.inserirSeNovo('cancelamentos', c, [['fila_envio', fila]]).then(function () {
          toast(evento ? 'Lançamento cancelado.' : 'Inspeção cancelada.');
          return renderLista().then(atualizarFaixa).then(function () { pedirBackgroundSync(); return sincronizar('cancelamento'); });
        });
      });
    });
  }

  function baixarTodasDoServidor() {
    var s = estado.sessao;
    Sync.configBackend().then(function (cfg) {
      var ad = Adaptadores.criar(cfg);
      if (!ad) throw new Error('Servidor não configurado.');
      toast('Baixando do servidor…');
      return ad.listarInspecoes(s.matricula);
    }).then(function (r) {
      var docs = (r.docs || []).map(function (d) { d._store = 'inspecoes'; return d; })
        .concat((r.eventos || []).map(function (d) { d._store = 'eventos'; return d; }));
      var cancs = r.cancelamentos || {};
      var novos = 0;
      return docs.reduce(function (p, d) {
        return p.then(function () {
          return DB.inserirSeNovo(d._store, { id: d.id, autor: d.autor, data: d.data, estado: d.status === 'PROCESSADO' ? 'PROCESSADA' : 'ENVIADA',
            processado_em: d.processado_em || null, criado_em: d.data && d.data.criado_em, _remota: true }).then(function (n) { if (n) novos++; });
        });
      }, Promise.resolve()).then(function () {
        return Object.keys(cancs).reduce(function (p, k) {
          return p.then(function () { return DB.inserirSeNovo('cancelamentos', Object.assign({ chave: k, _enviado_em: cancs[k].cancelado_em }, cancs[k])); });
        }, Promise.resolve());
      }).then(function () { toast(novos + ' registro(s) novo(s) do servidor.'); return renderLista(); });
    }).catch(function (e) { toast('Falha: ' + e.message, 6000); });
  }

  /* ---------------- admin ---------------- */
  function telaAdmin() {
    mostrar('admin');
    abrirAba('inspetores');
    renderInspetores();
    return Promise.all(['backend', 'endpoint', 'aparelho'].map(function (k) { return DB.cfg(k, ''); })).then(function (v) {
      var f = $('#form-config'); f.backend.value = v[0] || 'apps_script'; f.endpoint.value = v[1]; f.aparelho.value = v[2]; f.token.value = '';
    });
  }
  function abrirAba(nome) {
    $$('.aba').forEach(function (a) { a.classList.toggle('ativa', a.getAttribute('data-aba') === nome); a.setAttribute('aria-selected', a.getAttribute('data-aba') === nome); });
    $$('.aba-conteudo').forEach(function (c) { c.hidden = c.id !== 'aba-' + nome; });
  }

  function renderInspetores() {
    return Promise.all([Auth.inspetores(), DB.todos('fila_envio')]).then(function (r) {
      var pend = {}; r[1].forEach(function (f) { if (f.tipo === 'inspetor') pend[f.inspetor.matricula] = true; });
      var l = r[0].slice().sort(function (a, b) { return String(a.nome).localeCompare(String(b.nome), 'pt-BR'); });
      $('#lista-inspetores').innerHTML = '<div class="cartao"><h2>Inspetores (' + l.length + ')</h2>' + l.map(function (i) {
        var ativo = i.ativo !== false && i.ativo !== 0;
        return '<div class="insp-linha ' + (ativo ? '' : 'inativo') + '"><div><b>' + esc(i.nome) + '</b><br>' + esc(i.matricula) + ' · ' + esc(i.perfil) +
          (ativo ? '' : ' · DESATIVADO') + (pend[i.matricula] ? ' · aguardando envio' : '') + '</div><div class="btns">' +
          '<button class="btn pequeno" type="button" data-acao="editar" data-m="' + esc(i.matricula) + '">Editar</button>' +
          '<button class="btn pequeno" type="button" data-acao="pin" data-m="' + esc(i.matricula) + '">Redefinir PIN</button>' +
          (i.matricula !== estado.sessao.matricula ? '<button class="btn pequeno ' + (ativo ? 'perigo' : '') + '" type="button" data-acao="ativo" data-m="' + esc(i.matricula) + '">' + (ativo ? 'Desativar' : 'Reativar') + '</button>' : '') +
          '</div></div>';
      }).join('') + '</div>';
    });
  }

  function gravarInspetor(insp) {
    var s = estado.sessao, agora = new Date().toISOString();
    insp.atualizado_em = agora; insp.atualizado_por = s.matricula;
    return Auth.inspetores().then(function (l) {
      var nova = l.filter(function (i) { return String(i.matricula) !== String(insp.matricula); }).concat([insp]);
      var fila = { id: 'inspetor:' + insp.matricula + ':' + Date.now(), tipo: 'inspetor', inspetor: insp, por: s.matricula, tentativas: 0, criado_em: agora };
      return DB.putVarios([['cadastro', { chave: 'inspetores', valor: nova }], ['fila_envio', fila]]);
    }).then(function () { return renderInspetores(); }).then(atualizarFaixa).then(function () { pedirBackgroundSync(); sincronizar('inspetor'); });
  }

  function onSalvarInspetor(ev) {
    ev.preventDefault();
    var f = ev.target;
    var matricula = f.matricula.value.trim(), nome = f.nome.value.trim(), perfil = f.perfil.value, pin = f.pin.value.trim();
    if (!matricula || !nome) return msg('#msg-inspetor', 'Preencha matrícula e nome.', true);
    if (!/^[A-Za-z0-9._-]{1,30}$/.test(matricula)) return msg('#msg-inspetor', 'Matrícula: só letras, números, ponto, traço.', true);
    Auth.buscarInspetor(matricula).then(function (existe) {
      if (!existe && !Auth.pinValido(pin)) throw new Error('Informe um PIN de 4 a 6 dígitos.');
      if (pin && !Auth.pinValido(pin)) throw new Error('O PIN tem de 4 a 6 dígitos.');
      if (existe && existe.matricula === estado.sessao.matricula && perfil !== 'ADMIN') throw new Error('Você não pode tirar o seu próprio perfil ADMIN.');
      var insp = { matricula: matricula, nome: nome, perfil: perfil, ativo: existe ? existe.ativo !== false : true,
        sal: existe ? existe.sal : '', pin_hash: existe ? existe.pin_hash : '' };
      var p = Promise.resolve();
      if (pin) { insp.sal = Auth.novoSal(); p = Auth.hashPin(insp.sal, pin).then(function (h) { insp.pin_hash = h; }); }
      return p.then(function () { return gravarInspetor(insp); }).then(function () {
        f.reset(); $('#titulo-form-inspetor').textContent = 'Cadastrar inspetor';
        msg('#msg-inspetor', (existe ? 'Inspetor atualizado' : 'Inspetor cadastrado') + '. Vai para o servidor na próxima sincronização.');
      });
    }).catch(function (e) { msg('#msg-inspetor', e.message, true); });
  }

  function acaoInspetor(acao, matricula) {
    Auth.buscarInspetor(matricula).then(function (i) {
      if (!i) return;
      if (acao === 'editar') {
        var f = $('#form-inspetor');
        f.matricula.value = i.matricula; f.nome.value = i.nome; f.perfil.value = i.perfil; f.pin.value = '';
        $('#titulo-form-inspetor').textContent = 'Editar ' + i.nome + ' (PIN em branco = manter)';
        f.scrollIntoView({ behavior: 'smooth' });
      } else if (acao === 'ativo') {
        var ativo = i.ativo !== false && i.ativo !== 0;
        return modal(ativo ? 'Desativar inspetor' : 'Reativar inspetor', '<p>' + esc(i.nome) + ' (' + esc(i.matricula) + ')' +
          (ativo ? ' não poderá mais entrar nem enviar inspeções.' : ' volta a poder lançar inspeções.') + '</p>',
          [{ rotulo: 'Voltar', valor: false, classe: 'secundario' }, { rotulo: ativo ? 'Desativar' : 'Reativar', valor: true, classe: ativo ? 'perigo' : 'primario' }])
          .then(function (ok) { if (ok) return gravarInspetor(Object.assign({}, i, { ativo: !ativo })); });
      } else if (acao === 'pin') {
        return modal('Redefinir PIN de ' + i.nome, '<label>Novo PIN (4 a 6 dígitos)<input id="novo-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password"></label><p class="msg erro" id="msg-pin"></p>',
          [{ rotulo: 'Voltar', valor: null, classe: 'secundario' }, { rotulo: 'Salvar PIN', classe: 'primario', valor: 'ok', antes: function () {
            var p = $('#novo-pin').value.trim();
            if (!Auth.pinValido(p)) { $('#msg-pin').textContent = 'O PIN tem de 4 a 6 dígitos.'; return false; }
            acaoInspetor.pin = p;
          } }]).then(function (r) {
          if (r !== 'ok') return;
          var sal = Auth.novoSal();
          return Auth.hashPin(sal, acaoInspetor.pin).then(function (h) {
            acaoInspetor.pin = null;
            return gravarInspetor(Object.assign({}, i, { sal: sal, pin_hash: h }));
          }).then(function () { toast('PIN redefinido.'); });
        });
      }
    });
  }

  function onSalvarConfig(ev) {
    ev.preventDefault();
    var f = ev.target;
    var p = [DB.setCfg('backend', f.backend.value), DB.setCfg('endpoint', f.endpoint.value.trim()), DB.setCfg('aparelho', f.aparelho.value.trim() || 'aparelho')];
    if (f.token.value.trim()) p.push(DB.setCfg('token', f.token.value.trim()));
    Promise.all(p).then(function () { f.token.value = ''; msg('#msg-config', 'Configuração salva.'); sincronizar('config'); });
  }

  /** Testa separadamente LEITURA (GET do cadastro) e ENVIO (POST de consulta, não grava nada). */
  function testarConexao() {
    var f = $('#form-config');
    var linhas = [];
    function mostra(final) { msg('#msg-config', linhas.join(' | ') + (final ? '' : ' | testando…'), linhas.some(function (l) { return l.indexOf('✗') === 0; })); }
    DB.cfg('token', '').then(function (tk) {
      var ad = Adaptadores.criar({ backend: f.backend.value, endpoint: f.endpoint.value.trim(), token: f.token.value.trim() || tk, aparelho: f.aparelho.value });
      if (!ad) throw new Error('Preencha endereço e token.');
      msg('#msg-config', 'Testando leitura…');
      var t0 = Date.now();
      return ad.baixarCadastro().then(function (c) {
        linhas.push('✓ Leitura OK (' + (c.frotas || []).length + ' frotas, ' + (c.inspetores || []).length + ' inspetores, ' + (Date.now() - t0) + ' ms)');
      }, function (e) { linhas.push('✗ Leitura: ' + e.message); }).then(function () {
        mostra(false);
        var t1 = Date.now();
        return ad.baixarStatus(['teste-de-conexao'], []).then(function () {
          linhas.push('✓ Envio OK (' + (Date.now() - t1) + ' ms)');
        }, function (e) { linhas.push('✗ Envio: ' + e.message); });
      }).then(function () {
        linhas.push('Navegador: ' + (navigator.onLine === false ? 'offline' : 'online') + ' · versão ' + VERSAO_APP);
        mostra(true);
      });
    }).catch(function (e) { msg('#msg-config', e.message, true); });
  }

  /* ---------------- exportar / importar fila ---------------- */
  function exportarFila() {
    Promise.all([DB.todos('fila_envio'), DB.cfg('aparelho', '')]).then(function (r) {
      var fila = r[0];
      if (!fila.length) return toast('A fila está vazia: nada para exportar.');
      var refsInsp = fila.filter(function (f) { return f.tipo === 'inspecao'; }).map(function (f) { return f.ref; });
      var refsCanc = fila.filter(function (f) { return f.tipo === 'cancelamento'; }).map(function (f) { return f.ref; });
      var refsEv = fila.filter(function (f) { return f.tipo === 'evento'; }).map(function (f) { return f.ref; });
      return Promise.all([Promise.all(refsInsp.map(function (id) { return DB.get('inspecoes', id); })),
        Promise.all(refsCanc.map(function (k) { return DB.get('cancelamentos', k); })),
        Promise.all(refsEv.map(function (id) { return DB.get('eventos', id); }))]).then(function (d) {
        var pacote = {
          tipo: 'rodantes-fila', versao: 1, aparelho: r[1], exportado_em: new Date().toISOString(), exportado_por: estado.sessao.matricula,
          inspecoes: d[0].filter(Boolean).map(function (i) { return { id: i.id, autor: i.autor, data: i.data }; }),
          eventos: d[2].filter(Boolean).map(function (i) { return { id: i.id, autor: i.autor, data: i.data }; }),
          cancelamentos: d[1].filter(Boolean).map(function (c) { var x = Object.assign({}, c); delete x._enviado_em; delete x._recusa; return x; }),
          inspetores: fila.filter(function (f) { return f.tipo === 'inspetor'; }).map(function (f) { return { inspetor: f.inspetor, por: f.por }; })
        };
        var blob = new Blob([JSON.stringify(pacote, null, 1)], { type: 'application/json' });
        var nome = 'rodantes_fila_' + (r[1] || 'aparelho') + '_' + new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '') + '.json';
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = nome; document.body.appendChild(a); a.click();
        setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
        toast('Arquivo gerado: ' + pacote.inspecoes.length + ' inspeção(ões). Envie ao responsável.', 5000);
      });
    });
  }

  function importarFila(ev) {
    var arq = ev.target.files && ev.target.files[0];
    if (!arq) return;
    var leitor = new FileReader();
    leitor.onload = function () {
      var p;
      try { p = JSON.parse(leitor.result); } catch (e) { return msg('#msg-importar', 'Arquivo inválido (não é JSON).', true); }
      if (!p || p.tipo !== 'rodantes-fila') return msg('#msg-importar', 'Este arquivo não é uma fila do app Rodantes.', true);
      var agora = new Date().toISOString(), novos = 0, repetidos = 0;
      var tarefas = (p.inspecoes || []).map(function (i) {
        return function () {
          if (!i || !i.id || !i.data) return;
          return DB.inserirSeNovo('inspecoes', { id: i.id, autor: i.autor, data: i.data, estado: 'LOCAL', criado_em: i.data.criado_em || agora, importada_em: agora },
            [['fila_envio', { id: 'inspecao:' + i.id, tipo: 'inspecao', ref: i.id, tentativas: 0, criado_em: agora }]])
            .then(function (n) { if (n) novos++; else repetidos++; });
        };
      }).concat((p.eventos || []).map(function (i) {
        return function () {
          if (!i || !i.id || !i.data) return;
          return DB.inserirSeNovo('eventos', { id: i.id, autor: i.autor, data: i.data, estado: 'LOCAL', criado_em: i.data.criado_em || agora, importada_em: agora },
            [['fila_envio', { id: 'evento:' + i.id, tipo: 'evento', ref: i.id, tentativas: 0, criado_em: agora }]])
            .then(function (n) { if (n) novos++; else repetidos++; });
        };
      })).concat((p.cancelamentos || []).map(function (c) {
        return function () {
          if (!c || !c.chave) return;
          return DB.inserirSeNovo('cancelamentos', c, [['fila_envio', { id: 'cancelamento:' + c.chave, tipo: 'cancelamento', ref: c.chave, tentativas: 0, criado_em: agora }]]);
        };
      })).concat((p.inspetores || []).map(function (x) {
        return function () {
          return DB.put('fila_envio', { id: 'inspetor:' + x.inspetor.matricula + ':' + Date.now(), tipo: 'inspetor', inspetor: x.inspetor, por: x.por, tentativas: 0, criado_em: agora });
        };
      }));
      tarefas.reduce(function (pr, t) { return pr.then(t); }, Promise.resolve()).then(function () {
        msg('#msg-importar', 'Importado do aparelho "' + (p.aparelho || '?') + '": ' + novos + ' inspeção(ões) nova(s), ' + repetidos + ' já existia(m).');
        ev.target.value = '';
        return atualizarFaixa().then(function () { pedirBackgroundSync(); return sincronizar('importar'); });
      }).catch(function (e) { msg('#msg-importar', 'Erro: ' + e.message, true); });
    };
    leitor.readAsText(arq);
  }

  /* ---------------- instalação ---------------- */
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); estado.eventoInstalar = e;
    var b = $('#btn-instalar'); if (b) b.hidden = false;
  });
  window.addEventListener('appinstalled', function () { estado.eventoInstalar = null; $('#btn-instalar').hidden = true; toast('App instalado!'); });
  function instalar() {
    var e = estado.eventoInstalar;
    if (!e) return toast('Use o menu do navegador → "Instalar app" / "Adicionar à tela inicial".');
    e.prompt();
    e.userChoice.then(function () { estado.eventoInstalar = null; $('#btn-instalar').hidden = true; });
  }

  /* ---------------- início do app ---------------- */
  function ligarEventos() {
    $('#btn-tema').addEventListener('click', trocarTema);
    $('#form-setup').addEventListener('submit', onSetup);
    $('#form-evento').addEventListener('submit', onSalvarEvento);
    $('#e-frota').addEventListener('change', infoEvento);
    $('#form-login').addEventListener('submit', onLogin);
    $('#btn-ir-setup').addEventListener('click', function () {
      Auth.inspetores().then(function (l) {
        if (l.length) toast('Este aparelho já tem cadastro. Só o ADMIN muda o servidor (Administração → Configuração).', 5000);
        else ir('setup');
      });
    });
    document.addEventListener('click', function (e) {
      var alvo = e.target.closest('[data-ir]');
      if (alvo) { e.preventDefault(); ir(alvo.getAttribute('data-ir')); return; }
      var c = e.target.closest('.btn-cancelar');
      if (c) { cancelarInspecao(c.getAttribute('data-id')); return; }
      var ins = e.target.closest('[data-acao]');
      if (ins) { acaoInspetor(ins.getAttribute('data-acao'), ins.getAttribute('data-m')); return; }
      var fl = e.target.closest('[data-filtro]');
      if (fl) { estado.filtro = fl.getAttribute('data-filtro'); telaLista(); return; }
      var aba = e.target.closest('[data-aba]');
      if (aba) abrirAba(aba.getAttribute('data-aba'));
    });
    $('#btn-sync').addEventListener('click', function () { sincronizar('manual', true); });
    $('#btn-exportar').addEventListener('click', exportarFila);
    $('#btn-instalar').addEventListener('click', instalar);
    $('#btn-sair').addEventListener('click', function () { Auth.sair().then(function () { estado.sessao = null; ir('inicio'); }); });
    $('#btn-baixar-todas').addEventListener('click', baixarTodasDoServidor);
    $('#form-inspetor').addEventListener('submit', onSalvarInspetor);
    $('#btn-limpar-inspetor').addEventListener('click', function () { $('#titulo-form-inspetor').textContent = 'Cadastrar inspetor'; msg('#msg-inspetor', ''); });
    $('#form-config').addEventListener('submit', onSalvarConfig);
    $('#btn-testar').addEventListener('click', testarConexao);
    $('#arquivo-importar').addEventListener('change', importarFila);
    window.addEventListener('hashchange', rota);
    window.addEventListener('online', function () { atualizarFaixa(); sincronizar('online'); });
    window.addEventListener('offline', atualizarFaixa);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) sincronizar('visivel'); });
    try {
      var bc = new BroadcastChannel('rodantes');
      bc.onmessage = function (m) {
        if (m.data && m.data.tipo === 'sync-fim') carregarCadastro().then(atualizarFaixa).then(function () { if (telaAtual() === 'lista') renderLista(); });
      };
    } catch (e) { /* navegador antigo */ }
    setInterval(function () { if (!document.hidden) sincronizar('intervalo'); }, 60000);
  }

  function registrarSW() {
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker.register('sw.js').catch(function (e) { console.warn('SW não registrado', e); });
  }

  function iniciar() {
    $('#aviso-itm').hidden = !ITM.ITM_FICTICIO;
    registrarSW();
    ligarEventos();
    DB.cfg('tema', 'auto').then(aplicarTema);
    DB.cfg('aparelho', '').then(function (a) {
      if (!a) return DB.setCfg('aparelho', 'ap-' + Math.random().toString(36).slice(2, 8));
    }).then(carregarCadastro).then(atualizarFaixa).then(rota).then(function () {
      document.body.setAttribute('data-pronto', '1');
      sincronizar('abertura');
    }).catch(function (e) {
      document.body.innerHTML = '<main><h1>Erro ao abrir o banco de dados do aparelho</h1><p>' + esc(e.message) + '</p></main>';
    });
  }

  iniciar();
})();

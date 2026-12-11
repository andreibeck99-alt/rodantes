/* validacao.js — erros (bloqueiam) e avisos ("Salvar mesmo assim") da ficha. */
(function (raiz) {
  'use strict';
  var ITM = raiz.ITM || (typeof require !== 'undefined' ? require('./itm.js') : null);

  function diasEntre(a, b) {   // AAAA-MM-DD
    var da = Date.UTC(+a.slice(0, 4), +a.slice(5, 7) - 1, +a.slice(8, 10));
    var db = Date.UTC(+b.slice(0, 4), +b.slice(5, 7) - 1, +b.slice(8, 10));
    return Math.round((db - da) / 86400000);
  }

  function fmt(n, casas) {
    return Number(n).toLocaleString('pt-BR', { maximumFractionDigits: casas === undefined ? 1 : casas });
  }

  function dataBR(d) { return d ? d.slice(8, 10) + '/' + d.slice(5, 7) + '/' + d.slice(0, 4) : ''; }

  /**
   * ficha: valores do formulário (texto ou número); ctx: {modelo, hoje:'AAAA-MM-DD', ultima:{data, horimetro}|null}
   * Retorna {erros:[{campo,msg}], avisos:[{campo,msg}]}
   */
  function validar(ficha, ctx) {
    var erros = [], avisos = [];
    var modelo = ctx.modelo;
    if (!ficha.frota) erros.push({ campo: 'frota', msg: 'Escolha a frota.' });
    if (!ficha.data) erros.push({ campo: 'data', msg: 'Informe a data.' });
    else if (!/^\d{4}-\d{2}-\d{2}$/.test(ficha.data)) erros.push({ campo: 'data', msg: 'Data inválida.' });
    else if (ctx.hoje && ficha.data > ctx.hoje) erros.push({ campo: 'data', msg: 'Data futura não é permitida.' });
    var h = ITM.horimetro(ficha.horimetro);
    if (ficha.horimetro === '' || ficha.horimetro === null || ficha.horimetro === undefined) erros.push({ campo: 'horimetro', msg: 'Informe o horímetro.' });
    else if (h === null || h < 0) erros.push({ campo: 'horimetro', msg: 'Horímetro inválido.' });

    var temMedida = false;
    ITM.CAMPOS.forEach(function (campo) {
      var v = ficha[campo];
      if (v === '' || v === null || v === undefined) return;
      var c = ITM.componenteDoCampo(campo);
      if (c === 'passo' && modelo && !ITM.temTabela(modelo, 'passo')) return;
      var n = ITM.numero(v);
      if (n === null || n <= 0) { erros.push({ campo: campo, msg: ITM.rotuloCampo(campo) + ': valor inválido.' }); return; }
      temMedida = true;
      if (modelo && ITM.foraDaFaixa(modelo, c, n)) {
        var f = ITM.faixaEsperada(modelo, c);
        avisos.push({ campo: campo, msg: ITM.rotuloCampo(campo) + ' = ' + fmt(n, 2) + ' mm está fora da faixa esperada para o ' + modelo +
          ' (' + fmt(f.min, 1) + ' a ' + fmt(f.max, 1) + ' mm). Confira a medida.' });
      }
    });

    ITM.CAMPOS_ELEVADOR.forEach(function (campo) {
      var v = ficha[campo];
      if (v === '' || v === null || v === undefined) return;
      var n = ITM.numero(v), lado = campo.slice(-2).toUpperCase();
      if (n === null || n < 0) { erros.push({ campo: campo, msg: 'Corrente do elevador ' + lado + ': valor inválido.' }); return; }
      if (n > ITM.ELEVADOR_MAX_USUAL) {
        avisos.push({ campo: campo, msg: 'Corrente do elevador ' + lado + ' = ' + fmt(n, 2) + ' mm está acima do usual (até ' +
          fmt(ITM.ELEVADOR_MAX_USUAL, 0) + ' mm). Confira a medida.' });
      }
    });

    if (ITM.numero(ficha.elo_le) === null && ITM.numero(ficha.elo_ld) === null) {
      avisos.push({ campo: 'elo_le', msg: 'Sem medida de elo: o agente não consegue detectar troca de corrente sem ela.' });
    }

    var u = ctx.ultima;
    if (u && ficha.data && h !== null && !erros.some(function (e) { return e.campo === 'data' || e.campo === 'horimetro'; })) {
      var uh = ITM.numero(u.horimetro);
      if (u.data && ficha.data < u.data) {
        avisos.push({ campo: 'data', msg: 'Data anterior à última inspeção desta frota (' + dataBR(u.data) + ').' });
      }
      if (uh !== null && h < uh) {
        avisos.push({ campo: 'horimetro', msg: 'Horímetro menor que o da última inspeção (' + fmt(uh) + ' h em ' + dataBR(u.data) +
          '). Se o horímetro foi zerado ou trocado, registre isso na observação.' });
      } else if (uh !== null && u.data && ficha.data >= u.data) {
        var dias = diasEntre(u.data, ficha.data), delta = h - uh;
        var porDia = dias > 0 ? delta / dias : delta;
        if (porDia > 24) {
          avisos.push({ campo: 'horimetro', msg: 'Avanço de ' + fmt(delta) + ' h em ' + (dias > 0 ? dias + ' dia(s)' : 'menos de 1 dia') +
            ' desde a última inspeção (' + fmt(porDia) + ' h/dia, máximo 24). Confira o horímetro.' });
        }
      }
    }
    return { erros: erros, avisos: avisos };
  }

  /**
   * Intervenção (quando foi feito o giro/troca). ev: {tipo?, frota, data, horimetro}; ctx: {hoje, ultima, fase:'1'|'2' do cadastro}.
   * O tipo é obrigatório: sem inspeção confirmando, o lançamento vale com ele; com inspeção, vale o tipo da inspeção.
   */
  function validarEvento(ev, ctx) {
    var erros = [], avisos = [];
    if (ev.tipo !== 'GIRO' && ev.tipo !== 'DESTRUICAO') erros.push({ campo: 'tipo', msg: 'Escolha GIRO ou DESTRUIÇÃO.' });
    if (!ev.frota) erros.push({ campo: 'frota', msg: 'Escolha a frota.' });
    if (!ev.data || !/^\d{4}-\d{2}-\d{2}$/.test(ev.data)) erros.push({ campo: 'data', msg: 'Informe a data.' });
    else if (ctx.hoje && ev.data > ctx.hoje) erros.push({ campo: 'data', msg: 'Data futura não é permitida.' });
    var h = ITM.horimetro(ev.horimetro);
    if (ev.horimetro === '' || ev.horimetro === null || ev.horimetro === undefined) erros.push({ campo: 'horimetro', msg: 'Informe o horímetro.' });
    else if (h === null || h < 0) erros.push({ campo: 'horimetro', msg: 'Horímetro inválido.' });
    if (erros.length) return { erros: erros, avisos: avisos };

    if (ev.tipo === 'GIRO' && String(ctx.fase) === '2') {
      avisos.push({ campo: 'tipo', msg: 'Esta frota já consta como girada (2ª vida). Confira se não é uma DESTRUIÇÃO (corrente nova).' });
    }
    if (ev.tipo === 'DESTRUICAO' && String(ctx.fase) !== '2') {
      avisos.push({ campo: 'tipo', msg: 'Esta frota consta na 1ª vida: destruição sem giro registrado. Confirme se a corrente foi trocada antes do giro.' });
    }
    var u = ctx.ultima;
    if (u) {
      var uh = ITM.numero(u.horimetro);
      if (u.data && ev.data < u.data) avisos.push({ campo: 'data', msg: 'Data anterior à última inspeção desta frota (' + dataBR(u.data) + ').' });
      if (uh !== null && h < uh) {
        avisos.push({ campo: 'horimetro', msg: 'Horímetro menor que o da última inspeção (' + fmt(uh) + ' h). Se foi zerado ou trocado, registre na observação.' });
      } else if (uh !== null && u.data && ev.data >= u.data) {
        var dias = diasEntre(u.data, ev.data), delta = h - uh, porDia = dias > 0 ? delta / dias : delta;
        if (porDia > 24) avisos.push({ campo: 'horimetro', msg: 'Avanço de ' + fmt(delta) + ' h desde a última inspeção (' + fmt(porDia) + ' h/dia, máximo 24). Confira o horímetro.' });
      }
    }
    return { erros: erros, avisos: avisos };
  }

  var api = { validar: validar, validarEvento: validarEvento, diasEntre: diasEntre, fmt: fmt, dataBR: dataBR };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  raiz.Validacao = api;
})(typeof self !== 'undefined' ? self : this);

/*
 * itm.js — tabelas ITM e cálculo do % de desgaste (navegador, service worker e Node).
 *
 * O bloco entre ITM-INICIO e ITM-FIM é GERADO por tools/gerar_itm_js.py a partir
 * de tabelas_itm.py. Não edite à mão: rode o script de novo.
 */
(function (raiz) {
  'use strict';

  /* ITM-INICIO */
  var ITM_FICTICIO = true;
  var ITM_ORIGEM = "tests/fixtures/itm_ficticio/tabelas_itm.py";
  var TABELAS = {
    "CH570": {
      "elo": [40.0, 39.5, 39.0, 38.5, 38.0, 37.4, 36.8, 36.2, 35.5, 34.8, 34.0],
      "bucha": [47.0, 46.7, 46.4, 46.0, 45.7, 45.3, 44.9, 44.5, 44.0, 43.5, 43.0],
      "passo": [171.5, 172.0, 172.5, 173.0, 173.5, 174.0, 174.6, 175.2, 175.8, 176.4, 177.0],
      "rol_inf": [160.0, 158.8, 157.6, 156.4, 155.2, 154.0, 152.6, 151.2, 149.8, 148.0, 146.0],
      "rol_sup": [115.0, 114.0, 113.0, 112.0, 111.0, 110.0, 109.0, 108.0, 107.0, 106.0, 105.0],
      "motriz": [30.0, 29.2, 28.4, 27.6, 26.8, 26.0, 25.2, 24.4, 23.6, 22.8, 22.0],
      "guia": [25.0, 24.0, 23.0, 22.0, 21.0, 20.0, 19.0, 18.0, 17.0, 16.0, 15.0]
    },
    "CH950": {
      "elo": [44.0, 43.4, 42.8, 42.2, 41.6, 41.0, 40.3, 39.6, 38.9, 38.2, 37.5],
      "bucha": [52.0, 51.6, 51.2, 50.8, 50.4, 50.0, 49.5, 49.0, 48.5, 48.0, 47.5],
      "rol_inf": [180.0, 178.6, 177.2, 175.8, 174.4, 173.0, 171.4, 169.8, 168.2, 166.4, 164.5],
      "rol_sup": [125.0, 124.0, 123.0, 122.0, 121.0, 120.0, 119.0, 118.0, 117.0, 116.0, 115.0],
      "motriz": [34.0, 33.1, 32.2, 31.3, 30.4, 29.5, 28.6, 27.7, 26.8, 25.9, 25.0],
      "guia": [28.0, 26.9, 25.8, 24.7, 23.6, 22.5, 21.4, 20.3, 19.2, 18.1, 17.0]
    }
  };
  /* ITM-FIM */

  var PCT_MAX = 150;

  /* Limites do índice da fase (% do componente que equivale a índice 100). */
  var LIMITES = {
    1: { elo: 50, passo: 70, bucha: 100 },   // 1ª vida: caminho até o giro
    2: { elo: 100, passo: 100, bucha: 100 }  // 2ª vida (girada): caminho até a troca
  };

  var NOMES = {
    elo: 'Elo', bucha: 'Bucha', passo: 'Passo', rol_inf: 'Rolete inferior',
    rol_sup: 'Rolete superior', motriz: 'Roda motriz', guia: 'Roda guia'
  };

  var CAMPOS = (function () {
    var c = ['elo_le', 'elo_ld', 'bucha_le', 'bucha_ld', 'passo_le', 'passo_ld'];
    ['le', 'ld'].forEach(function (lado) {
      for (var i = 1; i <= 8; i++) c.push('rol_inf_' + lado + i);
    });
    return c.concat(['rol_sup_le', 'rol_sup_ld', 'motriz_le', 'motriz_ld', 'guia_le', 'guia_ld']);
  })();

  /** Converte texto pt-BR ("37,5") ou número em Number; vazio/inválido -> null. */
  function numero(v) {
    if (v === null || v === undefined) return null;
    if (typeof v === 'number') return isFinite(v) ? v : null;
    var s = String(v).trim().replace(/\s/g, '');
    if (s === '') return null;
    if (s.indexOf(',') >= 0) s = s.replace(/\./g, '').replace(',', '.');
    if (!/^[-+]?\d*\.?\d+$/.test(s)) return null;
    var n = parseFloat(s);
    return isFinite(n) ? n : null;
  }

  /** Nome do campo da ficha -> componente da tabela (elo_le -> elo, rol_inf_ld3 -> rol_inf). */
  function componenteDoCampo(campo) {
    if (/^rol_inf_/.test(campo)) return 'rol_inf';
    if (/^rol_sup_/.test(campo)) return 'rol_sup';
    return campo.replace(/_(le|ld)\d*$/, '');
  }

  function tabela(modelo, componente) {
    var t = TABELAS[modelo];
    return (t && t[componente]) || null;
  }

  function temTabela(modelo, componente) { return !!tabela(modelo, componente); }

  /**
   * % de desgaste: interpolação linear entre os pontos de 10 em 10%,
   * extrapolação pela última faixa até 150%. Em branco -> null. Mais novo que o 0% -> 0.
   */
  function pctDesgaste(modelo, componente, medida) {
    var v = numero(medida);
    if (v === null) return null;
    var tab = tabela(modelo, componente);
    if (!tab) return null;
    var sinal = tab[tab.length - 1] >= tab[0] ? 1 : -1;
    var m = sinal * v;
    var x = tab.map(function (t) { return sinal * t; });
    if (m <= x[0]) return 0;
    for (var i = 1; i < x.length; i++) {
      if (m <= x[i]) return (i - 1) * 10 + 10 * (m - x[i - 1]) / (x[i] - x[i - 1]);
    }
    var n = x.length - 1;
    return Math.min(100 + 10 * (m - x[n]) / (x[n] - x[n - 1]), PCT_MAX);
  }

  /** Faixa esperada: [novo − 50% da faixa ; limite + 100% da faixa], no sentido do desgaste. */
  function faixaEsperada(modelo, componente) {
    var tab = tabela(modelo, componente);
    if (!tab) return null;
    var novo = tab[0], lim = tab[tab.length - 1], faixa = Math.abs(lim - novo);
    var sinal = lim >= novo ? 1 : -1;
    var a = novo - sinal * 0.5 * faixa, b = lim + sinal * 1.0 * faixa;
    return { min: Math.min(a, b), max: Math.max(a, b), novo: novo, limite: lim };
  }

  function foraDaFaixa(modelo, componente, medida) {
    var v = numero(medida), f = faixaEsperada(modelo, componente);
    if (v === null || !f) return false;
    return v < f.min || v > f.max;
  }

  /** Classe do selo: verde < 70, amarelo 70–99, vermelho ≥ 100. */
  function corSelo(pct) {
    if (pct === null || pct === undefined) return '';
    if (pct >= 100) return 'vermelho';
    if (pct >= 70) return 'amarelo';
    return 'verde';
  }

  function media(a, b) {
    if (a === null && b === null) return null;
    if (a === null) return b;
    if (b === null) return a;
    return (a + b) / 2;
  }

  /**
   * Prévia do índice da fase.
   * fase 1 = 1ª vida (limites elo 50, passo 70, bucha 100); fase 2 = girada (todos 100).
   * Índice = maior (% médio LE/LD ÷ limite × 100) entre elo, bucha e passo.
   */
  function previa(modelo, ficha, fase) {
    fase = fase === 2 || fase === '2' ? 2 : 1;
    var lim = LIMITES[fase];
    var comps = [], governa = null, indice = null;
    ['elo', 'bucha', 'passo'].forEach(function (c) {
      if (!temTabela(modelo, c)) return;
      var pm = media(pctDesgaste(modelo, c, ficha[c + '_le']), pctDesgaste(modelo, c, ficha[c + '_ld']));
      if (pm === null) return;
      var rel = pm / lim[c] * 100;
      comps.push({ componente: c, nome: NOMES[c], pct: pm, limite: lim[c], indice: rel });
      if (indice === null || rel > indice) { indice = rel; governa = c; }
    });
    var pior = null;
    CAMPOS.forEach(function (campo) {
      var c = componenteDoCampo(campo);
      if (c !== 'rol_inf' && c !== 'rol_sup' && c !== 'motriz') return;
      var p = pctDesgaste(modelo, c, ficha[campo]);
      if (p === null) return;
      if (!pior || p > pior.pct) pior = { campo: campo, componente: c, nome: rotuloCampo(campo), pct: p };
    });
    return {
      fase: fase,
      limites: lim,
      indice: indice === null ? null : Math.round(indice),
      governa: governa,
      governaNome: governa ? NOMES[governa] : null,
      componentes: comps,
      pior: pior
    };
  }

  function rotuloCampo(campo) {
    var c = componenteDoCampo(campo);
    var m = /_(le|ld)(\d*)$/.exec(campo);
    if (!m) return NOMES[c] || campo;
    return (NOMES[c] || c) + ' ' + m[1].toUpperCase() + (m[2] ? ' ' + m[2] : '');
  }

  var api = {
    ITM_FICTICIO: ITM_FICTICIO, ITM_ORIGEM: ITM_ORIGEM, TABELAS: TABELAS, LIMITES: LIMITES,
    NOMES: NOMES, CAMPOS: CAMPOS, PCT_MAX: PCT_MAX,
    numero: numero, componenteDoCampo: componenteDoCampo, temTabela: temTabela,
    pctDesgaste: pctDesgaste, faixaEsperada: faixaEsperada, foraDaFaixa: foraDaFaixa,
    corSelo: corSelo, previa: previa, rotuloCampo: rotuloCampo
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  raiz.ITM = api;
})(typeof self !== 'undefined' ? self : this);

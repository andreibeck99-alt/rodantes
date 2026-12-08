/*
 * itm.js — tabelas ITM e cálculo do % de desgaste (navegador, service worker e Node).
 *
 * O bloco entre ITM-INICIO e ITM-FIM é GERADO por tools/gerar_itm_js.py a partir
 * de tabelas_itm.py. Não edite à mão: rode o script de novo.
 */
(function (raiz) {
  'use strict';

  /* ITM-INICIO */
  var ITM_FICTICIO = false;
  var ITM_ORIGEM = "tabelas_itm.py";
  var LIMITES_ITM = {"1": {"elo": 50.0, "passo": 70.0, "bucha": 100.0}, "2": {"elo": 100.0, "passo": 100.0, "bucha": 100.0}};
  var TABELAS = {
    "CH570": {
      "elo": [98.0, 97.1, 96.2, 95.0, 93.9, 92.8, 91.7, 90.5, 89.7, 88.6, 86.5],
      "bucha": [13.0, 12.2, 11.2, 9.6, 8.8, 8.2, 7.4, 6.8, 5.4, 4.9, 4.5],
      "passo": [684.2, 685.5, 687.0, 688.5, 690.1, 691.8, 693.5, 695.5, 697.5, 699.7, 702.0],
      "rol_inf": [200.0, 197.7, 195.3, 192.9, 190.6, 188.2, 185.8, 183.3, 180.9, 178.5, 176.0],
      "rol_sup": [150.0, 149.2, 148.2, 147.1, 145.9, 144.7, 143.4, 141.9, 140.4, 138.7, 137.0],
      "motriz": [187.0, 186.2, 184.9, 183.7, 182.3, 180.5, 179.1, 177.3, 175.9, 174.6, 173.5],
      "guia": [23.0, 23.7, 24.4, 25.2, 26.0, 26.8, 27.7, 28.7, 29.8, 30.8, 32.0]
    },
    "CH950": {
      "elo": [132.0, 131.2, 130.2, 129.2, 128.1, 127.0, 125.8, 124.5, 123.2, 121.8, 120.4],
      "bucha": [13.7, 13.2, 12.7, 12.2, 11.7, 11.2, 10.6, 9.2, 7.6, 5.8, 4.1],
      "rol_inf": [227.0, 224.1, 221.1, 218.1, 214.9, 211.8, 208.5, 205.2, 201.7, 198.2, 194.6],
      "rol_sup": [187.5, 184.8, 182.1, 179.4, 176.5, 173.6, 170.6, 167.5, 164.3, 160.6, 155.1],
      "motriz": [222.5, 220.9, 219.2, 217.4, 215.3, 213.2, 211.3, 209.4, 207.3, 205.2, 203.0],
      "guia": [22.0, 22.7, 23.4, 24.1, 24.9, 25.6, 26.4, 27.3, 28.1, 29.1, 30.0]
    }
  };
  /* ITM-FIM */

  var PCT_MAX = 150;

  /* Limites do índice da fase (% do componente que equivale a índice 100).
     Vêm de LIMITE_GIRO / LIMITE_DESTRUICAO do tabelas_itm.py quando gerados. */
  var LIMITES = (typeof LIMITES_ITM !== 'undefined' && LIMITES_ITM) || {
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

  /* Corrente do elevador (laudo: colunas AR/AS "CORRENTE L/E" e "CORRENTE L/D", em mm). Sem tabela ITM. */
  var CAMPOS_ELEVADOR = ['elevador_le', 'elevador_ld'];
  var ELEVADOR_MAX_USUAL = 5;   // no laudo as medidas vão de 0 a 3,5 mm; acima de 5 mm provavelmente é erro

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

  /**
   * Horímetro: aceita o ponto de milhar brasileiro. "17.740" = 17740 h (e não 17,74); "1.050" = 1050.
   * "17.740,5" e "17740,5" também valem. As medidas em mm continuam com numero() ("93.9" = 93,9).
   */
  function horimetro(v) {
    if (typeof v === 'string') {
      var s = v.trim().replace(/\s/g, '');
      if (/^\d{1,3}(\.\d{3})+$/.test(s)) return parseFloat(s.replace(/\./g, ''));
    }
    return numero(v);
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
   * Índice = maior (% da medida média LE/LD ÷ limite × 100) entre elo, bucha e passo.
   */
  function previa(modelo, ficha, fase) {
    fase = fase === 2 || fase === '2' ? 2 : 1;
    var lim = LIMITES[fase];
    var comps = [], governa = null, indice = null;
    ['elo', 'bucha', 'passo'].forEach(function (c) {
      if (!temTabela(modelo, c)) return;
      // como o agente: % da média das medidas LE/LD (não a média dos %)
      var mm = media(numero(ficha[c + '_le']), numero(ficha[c + '_ld']));
      var pm = mm === null ? null : pctDesgaste(modelo, c, mm);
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

  /** Menor e maior medida da tabela ITM (pontos de 0% e 100%) — o que a ficha mostra embaixo de cada campo. */
  function faixaTabela(modelo, componente) {
    var tab = tabela(modelo, componente);
    if (!tab) return null;
    var a = tab[0], b = tab[tab.length - 1];
    return { min: Math.min(a, b), max: Math.max(a, b) };
  }

  function rotuloCampo(campo) {
    var c = componenteDoCampo(campo);
    var m = /_(le|ld)(\d*)$/.exec(campo);
    if (!m) return NOMES[c] || campo;
    return (NOMES[c] || c) + ' ' + m[1].toUpperCase() + (m[2] ? ' ' + m[2] : '');
  }

  var api = {
    ITM_FICTICIO: ITM_FICTICIO, ITM_ORIGEM: ITM_ORIGEM, TABELAS: TABELAS, LIMITES: LIMITES,
    NOMES: NOMES, CAMPOS: CAMPOS, PCT_MAX: PCT_MAX, CAMPOS_ELEVADOR: CAMPOS_ELEVADOR, ELEVADOR_MAX_USUAL: ELEVADOR_MAX_USUAL,
    numero: numero, horimetro: horimetro, componenteDoCampo: componenteDoCampo, temTabela: temTabela,
    pctDesgaste: pctDesgaste, faixaEsperada: faixaEsperada, foraDaFaixa: foraDaFaixa,
    corSelo: corSelo, previa: previa, rotuloCampo: rotuloCampo, faixaTabela: faixaTabela
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  raiz.ITM = api;
})(typeof self !== 'undefined' ? self : this);

/* sw.js — precache do app (cache-first), limpeza de caches antigos e Background Sync. */
'use strict';
var VERSAO = 'v1.2.0';
var CACHE = 'rodantes-' + VERSAO;
var ARQUIVOS = [
  './',
  'index.html',
  'styles.css',
  'itm.js',
  'db.js',
  'adaptadores.js',
  'sync.js',
  'auth.js',
  'validacao.js',
  'app.js',
  'manifest.webmanifest',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'icons/icon-maskable-512.png',
  'icons/apple-touch-icon.png'
];

importScripts('db.js', 'adaptadores.js', 'sync.js');

/*
 * Hospedagens como o Cloudflare Pages redirecionam index.html -> / ("URLs bonitas").
 * O navegador RECUSA abrir uma página a partir de uma resposta redirecionada vinda do service
 * worker (ERR_FAILED no app instalado). Por isso toda resposta guardada é "limpa": copiamos o
 * corpo e os cabeçalhos para uma Response nova, sem a marca de redirecionamento.
 */
function limpar(resp) {
  if (!resp || !resp.redirected) return Promise.resolve(resp);
  return resp.blob().then(function (corpo) {
    return new Response(corpo, { status: resp.status, statusText: resp.statusText, headers: resp.headers });
  });
}

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return Promise.all(ARQUIVOS.map(function (u) {
      return fetch(new Request(u, { cache: 'reload' })).then(function (r) {
        if (!r.ok) throw new Error('precache falhou: ' + u + ' HTTP ' + r.status);
        return limpar(r).then(function (limpa) { return c.put(u, limpa); });
      });
    }));
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (nomes) {
    return Promise.all(nomes.filter(function (n) { return n.indexOf('rodantes-') === 0 && n !== CACHE; })
      .map(function (n) { return caches.delete(n); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (e) {
  var req = e.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;           // backend: sempre rede
  if (req.mode === 'navigate') {
    // a página do app é sempre a mesma (rotas por #), servida do cache e sem redirecionamento
    e.respondWith(caches.open(CACHE).then(function (c) {
      return c.match('./').then(function (r) { return r || c.match('index.html'); });
    }).then(function (r) {
      return r ? limpar(r) : fetch(req).then(limpar);
    }));
    return;
  }
  e.respondWith(caches.match(req, { cacheName: CACHE, ignoreSearch: true }).then(function (r) {
    return r ? limpar(r) : fetch(req);
  }));
});

self.addEventListener('sync', function (e) {
  if (e.tag === 'enviar-fila') {
    e.waitUntil(self.Sync.executar('background-sync').then(function (r) {
      if (r && r.tipoErro === 'rede') throw new Error('sem rede');   // o navegador tenta de novo
    }));
  }
});

self.addEventListener('message', function (e) {
  if (e.data === 'pular-espera') self.skipWaiting();
});

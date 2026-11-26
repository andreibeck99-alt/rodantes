/* sw.js — precache do app (cache-first), limpeza de caches antigos e Background Sync. */
'use strict';
var VERSAO = 'v1.1.0';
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

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return c.addAll(ARQUIVOS.map(function (u) { return new Request(u, { cache: 'reload' }); }));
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
    e.respondWith(caches.match('index.html', { cacheName: CACHE }).then(function (r) { return r || fetch(req); }));
    return;
  }
  e.respondWith(caches.match(req, { cacheName: CACHE, ignoreSearch: true }).then(function (r) {
    return r || fetch(req);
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

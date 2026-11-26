// Servidor estático que imita o Cloudflare Pages: "URLs bonitas" (/index.html -> 308 -> /,
// /x.html -> 308 -> /x) e o cabeçalho de no-cache do sw.js definido em app/_headers.
// Uso: node tests/e2e/servidor_cloudflare.js <pasta> <porta>
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const [raiz, porta] = [path.resolve(process.argv[2]), Number(process.argv[3])];
const TIPOS = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png',
  '.webmanifest': 'application/manifest+json', '.json': 'application/json' };

http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  let p = decodeURIComponent(url.pathname);
  if (p.endsWith('.html')) {                                   // igual ao Cloudflare
    const destino = p.endsWith('/index.html') ? p.slice(0, -'index.html'.length) : p.slice(0, -5);
    res.writeHead(308, { Location: destino + url.search });
    return res.end();
  }
  let arq = path.join(raiz, p);
  if (!arq.startsWith(raiz)) { res.writeHead(403); return res.end(); }
  if (p.endsWith('/')) arq = path.join(arq, 'index.html');
  else if (!fs.existsSync(arq) && fs.existsSync(arq + '.html')) arq += '.html';
  fs.readFile(arq, (erro, dados) => {
    if (erro) { res.writeHead(404); return res.end('404'); }
    const h = { 'Content-Type': TIPOS[path.extname(arq)] || 'application/octet-stream' };
    if (p === '/sw.js' || p === '/manifest.webmanifest') h['Cache-Control'] = 'no-cache';
    res.writeHead(200, h);
    res.end(dados);
  });
}).listen(porta, '127.0.0.1');

import http from 'node:http';
export function startEcho(port) {
  const state = { navUA: [], navAcceptLang: [] };
  const srv = http.createServer((req, res) => {
    if (req.url.startsWith('/headers')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      return res.end(JSON.stringify(req.headers));
    }
    if (req.url.startsWith('/probe')) {
      state.navUA.push(req.headers['user-agent']);
      state.navAcceptLang.push(req.headers['accept-language']);
      res.writeHead(200, { 'content-type': 'text/html' });
      return res.end('<!doctype html><title>probe</title><p>probe</p>');
    }
    res.writeHead(404); res.end();
  });
  return new Promise(r => srv.listen(port, '127.0.0.1', () => r({ srv, state })));
}

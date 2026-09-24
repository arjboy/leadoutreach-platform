// Stand-in sidecar for lifecycle tests: announces a port, exits when stdin closes (like the real bridge).
const http = require('http');
const srv = http.createServer((req, res) => {
  const ok = req.headers.authorization === 'Bearer ' + process.env.LEADGEN_WA_TOKEN;
  res.writeHead(ok ? 200 : 401, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(ok ? { ok: true, pid: process.pid } : { ok: false, error: 'unauthorized' }));
});
srv.listen(0, '127.0.0.1', () => {
  process.stdout.write(JSON.stringify({ event: 'listening', port: srv.address().port, pid: process.pid }) + '\n');
});
process.stdin.on('end', () => process.exit(0));
process.stdin.on('close', () => process.exit(0));
process.stdin.resume();

import { createReadStream, existsSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize, resolve, sep } from 'node:path';

const [, , root, port] = process.argv;
const base = resolve(root);

const contentTypes = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
};

const server = createServer((req, res) => {
  let pathname;
  try {
    pathname = decodeURIComponent(new URL(req.url ?? '/', 'http://localhost').pathname);
  } catch {
    res.writeHead(400).end();
    return;
  }

  let file = resolve(base, `.${normalize(pathname)}`);
  if (file !== base && !file.startsWith(base + sep)) {
    res.writeHead(403).end();
    return;
  }
  if (!existsSync(file) || statSync(file).isDirectory()) {
    const backendPath =
      pathname === '/api' ||
      pathname.startsWith('/api/') ||
      pathname === '/.auth' ||
      pathname.startsWith('/.auth/');
    if (extname(pathname) || backendPath) {
      res.writeHead(404).end();
      return;
    }
    file = join(base, 'index.html');
  }
  res.writeHead(200, {
    'Content-Type': contentTypes[extname(file)] ?? 'application/octet-stream',
    // Shell and remotes are served from different ports during E2E runs.
    'Access-Control-Allow-Origin': '*',
  });
  createReadStream(file).pipe(res);
});

server.on('error', (error) => {
  console.error(`Static server failed: ${error.message}`);
  process.exitCode = 1;
});

server.listen(Number(port), 'localhost');

// Node integration tests live outside the browser-only src TypeScript project.
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { beforeAll, describe, expect, test } from 'vitest';

// Run Vite in Node: importing esbuild into the dashboard's jsdom test realm
// breaks its Uint8Array invariant. This probe uses the actual configured proxy
// and a disposable HTTP upstream. The accepted socket peer is the only mocked
// input, allowing the LAN cases to run on CI without a LAN interface. No
// platform service or exchange is contacted.
const probe = String.raw`
import { createServer as createHttpServer, request } from 'node:http';
import { createServer, loadConfigFromFile } from 'vite';

let peer = '127.0.0.1';
const upstream = createHttpServer((req, res) => {
  res.setHeader('Content-Type', 'application/json');
  res.end(JSON.stringify({ chain: req.headers['x-forwarded-for'] ?? null }));
});
await new Promise(resolve => upstream.listen(0, '127.0.0.1', resolve));
let vite;
try {
  const loaded = await loadConfigFromFile({ command: 'serve', mode: 'test' }, 'vite.config.ts');
  const apiProxy = loaded?.config.server?.proxy?.['/api'];
  if (!apiProxy || typeof apiProxy === 'string') throw new Error('Missing dashboard API proxy');
  vite = await createServer({
    configFile: false, appType: 'custom', logLevel: 'silent',
    optimizeDeps: { noDiscovery: true, include: [] },
    server: {
      host: '127.0.0.1', port: 0, hmr: false, watch: null,
      proxy: { '/api': { ...apiProxy, target: 'http://127.0.0.1:' + upstream.address().port } },
    },
    plugins: [{
      name: 'test-accepted-peer',
      configureServer(server) {
        server.middlewares.use((req, _res, next) => {
          Object.defineProperty(req.socket, 'remoteAddress', { configurable: true, value: peer });
          next();
        });
      },
    }],
  });
  await vite.listen();
  const port = vite.httpServer.address().port;
  async function chain(acceptedPeer, supplied) {
    peer = acceptedPeer;
    return new Promise((resolve, reject) => {
      const req = request({
        hostname: '127.0.0.1', port, path: '/api/v1/emergency/kill-switch', method: 'POST',
        headers: { 'X-Flow-Action': 'testnet-control', ...(supplied === undefined ? {} : { 'X-Forwarded-For': supplied }) },
      }, response => {
        let body = '';
        response.setEncoding('utf8');
        response.on('data', chunk => { body += chunk; });
        response.on('end', () => {
          try { resolve(JSON.parse(body).chain); }
          catch (error) { reject(error); }
        });
      });
      req.on('error', reject);
      req.end();
    });
  }
  const results = {
    local: await chain('127.0.0.1'),
    remote: await chain('192.168.1.20'),
    spoofed: await chain('192.168.1.20', '127.0.0.1'),
    spoofedChain: await chain('::ffff:192.168.1.20', '127.0.0.1,::1'),
  };
  process.stdout.write(JSON.stringify(results));
} finally {
  await vite?.close();
  await new Promise((resolve, reject) => upstream.close(error => error ? reject(error) : resolve()));
}
`;

describe('dashboard proxy preserves the real ingress peer', () => {
  let results: Record<string, string | null>;
  beforeAll(async () => {
    const { stdout } = await promisify(execFile)(process.execPath, ['--input-type=module', '-e', probe], { timeout: 15_000 });
    results = JSON.parse(stdout) as Record<string, string | null>;
  }, 20_000);

  test('an actual local UI request retains a loopback chain', () => {
    expect(results.local).toBe('127.0.0.1');
  });

  test('LAN ingress is forwarded even when Origin and XFF are absent', () => {
    expect(results.remote).toBe('192.168.1.20');
  });

  test('a spoofed loopback XFF cannot replace the accepted LAN socket peer', () => {
    expect(results.spoofed).toBe('127.0.0.1,192.168.1.20');
  });

  test('an attacker-supplied chain never suppresses the appended socket peer', () => {
    expect(results.spoofedChain).toBe('127.0.0.1,::1,::ffff:192.168.1.20');
  });
});

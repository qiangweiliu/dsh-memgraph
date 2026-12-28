/**
 * DeepSeek Harness (dsh) Cordis Server Plugin for dsh-memgraph v2:
 * 1. Auto-ensures the shared local Python `dsh-memgraph serve` HTTP Daemon is running.
 * 2. Mounts same-origin proxy endpoints (`/memgraph/*`) onto DSH's `webServer` (including SSE).
 * 3. Registers native DSH Agent tools (`memory_query`, `memory_sync`, `memory_consolidate`,
 *    `memory_detail`, `memory_days`, `memory_graph_stats`) with AbortSignal -> POST /cancel wiring.
 */

import http from 'node:http';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

export const name = 'dsh-memgraph';

const DSH_HOME = process.env.DSH_HOME
  || join(process.env.USERPROFILE || process.env.HOME || homedir(), '.dsh');

function resolvePythonBin(config) {
  if (config?.pythonPath && existsSync(config.pythonPath)) return config.pythonPath;
  if (process.env.DSH_MEMGRAPH_PYTHON && existsSync(process.env.DSH_MEMGRAPH_PYTHON)) {
    return process.env.DSH_MEMGRAPH_PYTHON;
  }
  const candidates = [
    'D:\\Python314\\python.exe',
    'C:\\Python314\\python.exe',
    'python',
  ];
  for (const cand of candidates) {
    if (cand === 'python' || existsSync(cand)) return cand;
  }
  return 'python';
}

function probeHealth(daemonUrl, timeoutMs = 1500) {
  return new Promise((resolve) => {
    try {
      const target = new URL('/health', daemonUrl);
      const req = http.get(target, { timeout: timeoutMs }, (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      });
      req.on('error', () => resolve(false));
      req.on('timeout', () => {
        req.destroy();
        resolve(false);
      });
    } catch {
      resolve(false);
    }
  });
}

function callDaemonJson(daemonUrl, method, path, { body, headers = {}, signal, requestId } = {}) {
  return new Promise((resolve, reject) => {
    const target = new URL(path, daemonUrl);
    const payload = body !== undefined ? Buffer.from(JSON.stringify(body), 'utf-8') : null;
    const reqHeaders = {
      Accept: 'application/json',
      ...headers,
    };
    if (requestId) reqHeaders['X-Request-Id'] = requestId;
    if (payload) {
      reqHeaders['Content-Type'] = 'application/json';
      reqHeaders['Content-Length'] = String(payload.length);
    }

    let settled = false;
    const req = http.request(
      target,
      { method, headers: reqHeaders, timeout: 60000 },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          if (settled) return;
          settled = true;
          const raw = Buffer.concat(chunks).toString('utf-8');
          let parsed = {};
          try {
            parsed = raw.trim() ? JSON.parse(raw) : {};
          } catch {
            parsed = { raw };
          }
          resolve({ status: res.statusCode || 500, data: parsed });
        });
      },
    );

    const onAbort = () => {
      if (requestId) {
        // Immediately notify daemon to abort in-flight stage cleanly
        callDaemonJson(daemonUrl, 'POST', '/cancel', {
          body: { request_id: requestId, reason: 'dsh_turn_aborted' },
        }).catch(() => {});
      }
      req.destroy(new Error('Request aborted by DSH'));
    };

    if (signal) {
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener('abort', onAbort, { once: true });
    }

    req.on('error', (err) => {
      if (signal) signal.removeEventListener('abort', onAbort);
      if (!settled) {
        settled = true;
        reject(err);
      }
    });

    req.on('close', () => {
      if (signal) signal.removeEventListener('abort', onAbort);
    });

    if (payload) req.write(payload);
    req.end();
  });
}

function proxyRequest(daemonUrl, upstreamPath, request, response) {
  const incoming = new URL(request.url ?? upstreamPath, 'http://localhost');
  const target = new URL(upstreamPath + incoming.search, daemonUrl);
  const fwdHeaders = { ...request.headers, host: target.host };
  delete fwdHeaders['accept-encoding'];

  const upstream = http.request(
    target,
    { method: request.method || 'GET', headers: fwdHeaders },
    (upRes) => {
      response.writeHead(upRes.statusCode || 502, upRes.headers);
      upRes.pipe(response);
    },
  );

  upstream.on('error', (err) => {
    if (!response.headersSent) {
      response.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
      response.end(JSON.stringify({ error: `dsh-memgraph daemon unreachable: ${err.message}`, daemonUrl }));
    }
  });

  request.on('close', () => {
    if (!upstream.destroyed) upstream.destroy();
  });

  request.pipe(upstream);
}

const TOOL_SPECS = [
  {
    name: 'memory_query',
    description:
      'Query dsh global/local knowledge-graph memory via L4 Arbitration & RRF Multi-Arm Retrieval (PPR + FTS5 + Vector). Supports bi-temporal time-travel (as_of, include_invalidated) and on-demand raw provenance hydration.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['query'],
      properties: {
        query: { type: 'string', description: 'Natural-language memory query' },
        cwd: { type: 'string', description: 'Current workspace directory path for local/global arbitration' },
        active_project: { type: 'string', description: 'Optional project name override' },
        as_of: { type: 'string', description: 'Optional ISO timestamp for bi-temporal time-travel' },
        include_invalidated: { type: 'boolean', description: 'Include historically superseded facts' },
        hydrate: { type: 'boolean', description: 'Hydrate raw dsh memory snippets via provenance pointers' },
        top_k: { type: 'integer', minimum: 1, maximum: 25 },
        force_strategy: { type: 'string', enum: ['local', 'global', 'hybrid_escalate'] },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const reqId = `dsh-tool-${randomUUID().slice(0, 8)}`;
      const sessionId = exec?.agent?.sessionId || exec?.sessionId || undefined;
      return callDaemonJson(daemonUrl, 'POST', '/query', {
        body: { ...args, session_id: sessionId, request_id: reqId },
        requestId: reqId,
        signal: exec?.signal,
      });
    },
  },
  {
    name: 'memory_sync',
    description: 'Run incremental L1 directory & daily summarization sync + L2A bi-temporal graph delta update.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        force: { type: 'boolean', description: 'Force re-ingestion ignoring watermarks' },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const reqId = `dsh-tool-${randomUUID().slice(0, 8)}`;
      const sessionId = exec?.agent?.sessionId || exec?.sessionId || undefined;
      return callDaemonJson(daemonUrl, 'POST', '/sync', {
        body: { force: Boolean(args?.force), session_id: sessionId, request_id: reqId },
        requestId: reqId,
        signal: exec?.signal,
      });
    },
  },
  {
    name: 'memory_consolidate',
    description: 'Run L2C background graph consolidation (entity alias merging, community summaries, edge decay).',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    async invoke(daemonUrl, _args, exec) {
      const reqId = `dsh-tool-${randomUUID().slice(0, 8)}`;
      const sessionId = exec?.agent?.sessionId || exec?.sessionId || undefined;
      return callDaemonJson(daemonUrl, 'POST', '/consolidate', {
        body: { session_id: sessionId, request_id: reqId },
        requestId: reqId,
        signal: exec?.signal,
      });
    },
  },
  {
    name: 'memory_detail',
    description: 'Follow provenance pointers of a summarized MemoryEvent back to dsh read-only raw session records.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['event_id'],
      properties: {
        event_id: { type: 'string' },
        context_lines: { type: 'integer', minimum: 0, maximum: 20 },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const qs = new URLSearchParams({
        event_id: String(args.event_id),
        context_lines: String(args.context_lines ?? 3),
      });
      return callDaemonJson(daemonUrl, 'GET', `/detail?${qs.toString()}`, { signal: exec?.signal });
    },
  },
  {
    name: 'memory_days',
    description: 'List summarized daily timelines and key events (optionally filtered to one YYYY-MM-DD day).',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        day: { type: 'string', description: 'Optional YYYY-MM-DD day filter' },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const path = args?.day ? `/days?day=${encodeURIComponent(String(args.day))}` : '/days';
      return callDaemonJson(daemonUrl, 'GET', path, { signal: exec?.signal });
    },
  },
  {
    name: 'memory_graph_stats',
    description: 'Return bi-temporal graph statistics and optional Mermaid flowchart.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        include_mermaid: { type: 'boolean' },
        scope: { type: 'string', enum: ['local', 'global'] },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const statsRes = await callDaemonJson(daemonUrl, 'GET', '/stats', { signal: exec?.signal });
      const out = { stats: statsRes.data };
      if (args?.include_mermaid) {
        const qs = args.scope ? `?scope=${encodeURIComponent(String(args.scope))}` : '';
        const mRes = await callDaemonJson(daemonUrl, 'GET', `/export-graph${qs}`, { signal: exec?.signal });
        out.mermaid = mRes.data?.mermaid || '';
      }
      return { status: 200, data: out };
    },
  },
];

export function apply(ctx, config = {}) {
  const daemonUrl = String(config.daemonUrl || process.env.DSH_MEMGRAPH_DAEMON_URL || 'http://127.0.0.1:18765').replace(/\/+$/, '');
  const configPath = String(config.configPath || join(DSH_HOME, 'memgraph', 'dsh-memgraph.config.json'));
  const autoStart = config.autoStartDaemon !== false;
  const pythonBin = resolvePythonBin(config);

  let spawnedChild = null;
  let ensurePromise = null;

  async function ensureDaemon() {
    if (await probeHealth(daemonUrl)) return true;
    if (!autoStart) return false;
    if (ensurePromise) return ensurePromise;

    ensurePromise = (async () => {
      try {
        const u = new URL(daemonUrl);
        const host = u.hostname || '127.0.0.1';
        const port = u.port || '18765';
        const args = ['-m', 'dsh_memgraph'];
        if (existsSync(configPath)) {
          args.push('--config', configPath);
        }
        args.push('serve', '--host', host, '--port', String(port));

        const child = spawn(pythonBin, args, {
          stdio: 'ignore',
          windowsHide: true,
        });
        child.unref?.();
        spawnedChild = child;
        child.on('exit', () => {
          if (spawnedChild === child) spawnedChild = null;
        });

        for (let i = 0; i < 30; i += 1) {
          if (await probeHealth(daemonUrl, 500)) return true;
          await new Promise((r) => setTimeout(r, 250));
        }
      } catch (err) {
        ctx.logger?.warn?.(`[dsh-memgraph] failed to auto-start daemon: ${String(err?.message ?? err)}`);
      } finally {
        ensurePromise = null;
      }
      return false;
    })();
    return ensurePromise;
  }

  // Trigger background daemon check/start immediately on host boot
  ensureDaemon().catch(() => {});

  // 1. Mount same-origin HTTP & SSE proxy routes on DSH webServer
  ctx.inject?.(['webServer'], (host) => {
    const routes = [
      '/health',
      '/status',
      '/traces',
      '/events',
      '/ui',
      '/stats',
      '/days',
      '/detail',
      '/export-graph',
      '/query',
      '/sync',
      '/consolidate',
      '/cancel',
    ];
    const registerAll = () => {
      const disposers = routes.map((subPath) =>
        host.webServer.register({
          kind: 'exact',
          path: `/memgraph${subPath}`,
          handler: async (request, response) => {
            await ensureDaemon();
            proxyRequest(daemonUrl, subPath, request, response);
          },
        }),
      );
      return () => {
        for (const d of disposers) {
          try { d(); } catch { /* noop */ }
        }
      };
    };
    if (typeof host.effect === 'function') {
      host.effect(registerAll, 'dsh-memgraph: http & sse proxy routes');
    } else {
      const off = registerAll();
      ctx.on?.('dispose', off);
    }
  });

  // 2. Register native DSH Agent tools with live AbortSignal cancellation
  ctx.inject?.(['tools'], (scope) => {
    const disposers = [];
    for (const spec of TOOL_SPECS) {
      try {
        const off = scope.tools.register({
          name: spec.name,
          description: spec.description,
          parameters: spec.parameters,
          output: {
            schema: { type: 'object', additionalProperties: true },
            render: (_a, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }],
          },
          presentCall: () => ({ card: 'generic', kind: 'other' }),
          async execute(args, exec) {
            const ok = await ensureDaemon();
            if (!ok) {
              return { error: `dsh-memgraph daemon not reachable at ${daemonUrl}` };
            }
            try {
              const res = await spec.invoke(daemonUrl, args || {}, exec);
              return res.data;
            } catch (err) {
              return { cancelled: Boolean(exec?.signal?.aborted), error: String(err?.message ?? err) };
            }
          },
        });
        if (typeof off === 'function') disposers.push(off);
      } catch (err) {
        ctx.logger?.warn?.(`[dsh-memgraph] tool ${spec.name} unavailable: ${String(err?.message ?? err)}`);
      }
    }
    if (disposers.length) {
      ctx.on?.('dispose', () => {
        for (const off of disposers) {
          try { off(); } catch { /* noop */ }
        }
      });
    }
  });

  ctx.on?.('dispose', () => {
    if (spawnedChild && !spawnedChild.killed) {
      try { spawnedChild.kill(); } catch { /* noop */ }
      spawnedChild = null;
    }
  });
}

export default { name, apply };

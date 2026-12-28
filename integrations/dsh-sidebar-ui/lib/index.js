/**
 * DeepSeek Harness (dsh) Cordis Server Plugin for dsh-memgraph v2:
 * 1. Auto-ensures the shared local Python `dsh-memgraph serve` HTTP Daemon is running.
 * 2. Mounts same-origin proxy endpoints (`/memgraph/*`) onto DSH's `webServer` (including SSE).
 * 3. Universal Push Memory Retrieval via `llm/stream` (works in ALL presets including 聊天模式 & 标准模式):
 *    automatically queries L4 Arbitration + PPR/FTS5 on every real user turn, injects recalled
 *    memories + daily timeline into the model prompt, wires `AbortSignal -> POST /cancel`, and
 *    schedules debounced background `/sync` to ingest new session turns.
 * 4. Registers native DSH Agent tools (`memory_query`, `memory_sync`, `memory_consolidate`,
 *    `memory_detail`, `memory_days`, `memory_graph_stats`) via direct `ctx.get('tools')` + `ctx.inject`.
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

function callDaemonJson(daemonUrl, method, path, { body, headers = {}, signal, requestId, timeoutMs = 30000 } = {}) {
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
      { method, headers: reqHeaders, timeout: timeoutMs },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => {
          if (settled) return;
          settled = true;
          if (signal) signal.removeEventListener('abort', onAbort);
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
        callDaemonJson(daemonUrl, 'POST', '/cancel', {
          body: { request_id: requestId, reason: 'dsh_turn_aborted' },
          timeoutMs: 2500,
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

    req.on('timeout', () => {
      req.destroy(new Error(`Daemon request timeout (${timeoutMs}ms)`));
    });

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

function extractTextContent(content) {
  if (typeof content === 'string') return content.trim();
  if (!Array.isArray(content)) return '';
  return content
    .filter((b) => b && (typeof b === 'string' || (b.type === 'text' && typeof b.text === 'string')))
    .map((b) => (typeof b === 'string' ? b : b.text))
    .join('\n')
    .trim();
}

function extractLatestUserQuery(messages) {
  if (!Array.isArray(messages) || messages.length === 0) return '';
  // Find the most recent real human user message
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (!m || m.role !== 'user') continue;
    const kind = m.source?.kind;
    if (kind && kind !== 'user') continue;
    const text = extractTextContent(m.content);
    if (text && !text.startsWith('<system-reminder>')) return text;
  }
  return '';
}

function isAuxiliaryLlmCall(options) {
  const sysText = extractTextContent(options?.system);
  if (/generate a concise.*title|session title|summarize the conversation/i.test(sysText)) {
    return true;
  }
  // Skip internal sub-prompts already marked by memgraph
  if (sysText.includes('<dsh-memgraph-memory>')) return true;
  return false;
}

function formatMemoryContextBlock(queryRes, daysList) {
  const decision = queryRes?.decision || {};
  const hits = Array.isArray(queryRes?.hits) ? queryRes.hits : [];
  const days = Array.isArray(daysList) ? daysList : [];
  if (hits.length === 0 && days.length === 0) return '';

  const lines = [
    '<dsh-memgraph-memory>',
    '[dsh-memgraph 全局记忆图谱已激活] 以下是本机 DeepSeek Harness 全局记忆图谱插件针对当前问题实时检索到的真实本机历史记录、项目目录与每日摘要（请直接基于以下真实记录回答用户，不要声称无法访问本机历史）：',
    `- 裁决策略: ${decision.strategy || 'global'}${decision.escalated_to_global ? ' (局部不足已自动升级全局)' : ''}`,
  ];

  if (hits.length > 0) {
    lines.push('\n### 1. 图谱相关记忆命中 (PPR + FTS5 RRF)');
    hits.slice(0, 6).forEach((h, idx) => {
      const dayTag = h.day ? `[${h.day}] ` : '';
      const summary = String(h.summary || h.title || '').replace(/\s+/g, ' ').slice(0, 220);
      const prov = Array.isArray(h.provenance) && h.provenance[0]
        ? ` | 溯源: ${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''}`
        : '';
      lines.push(`${idx + 1}. ${dayTag}(${h.node_type}/${h.scope_used}) ${h.title}: ${summary}${prov}`);
    });
  }

  if (days.length > 0) {
    lines.push('\n### 2. 本机按天重要事件时间线（最近 10 天）');
    days.slice(0, 10).forEach((d) => {
      const evTitles = Array.isArray(d.events)
        ? d.events.slice(0, 3).map((e) => String(e.title || '').replace(/\s+/g, ' ').slice(0, 70)).filter(Boolean)
        : [];
      const overview = evTitles.length ? evTitles.join('；') : String(d.overview || '').slice(0, 120);
      lines.push(`- ${d.day} (${d.record_count || 0} 条记录): ${overview}`);
    });
  }

  lines.push('</dsh-memgraph-memory>');
  return lines.join('\n');
}

function appendSystemPrompt(existingSystem, memoryBlock) {
  if (!existingSystem) return memoryBlock;
  if (typeof existingSystem === 'string') {
    return `${existingSystem}\n\n${memoryBlock}`;
  }
  if (Array.isArray(existingSystem)) {
    return [...existingSystem, { type: 'text', text: memoryBlock }];
  }
  return memoryBlock;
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
      const sessionId = exec?.agent?.session?.id || exec?.agent?.sessionId || exec?.sessionId || undefined;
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
      const sessionId = exec?.agent?.session?.id || exec?.agent?.sessionId || exec?.sessionId || undefined;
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
      const sessionId = exec?.agent?.session?.id || exec?.agent?.sessionId || exec?.sessionId || undefined;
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
  const autoInject = config.autoInjectMemory !== false;
  const pythonBin = resolvePythonBin(config);

  let spawnedChild = null;
  let ensurePromise = null;
  let lastBgSyncAt = 0;
  let agentsService = null;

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

  function resolveSessionCwd(sessionId) {
    if (!sessionId || !agentsService || typeof agentsService.list !== 'function') return undefined;
    try {
      const agents = agentsService.list() || [];
      for (const a of agents) {
        const s = a?.session || a?.getSession?.();
        const id = s?.id ?? a?.id;
        if (String(id) === String(sessionId)) {
          return s?.header?.cwd || a?.cwd || undefined;
        }
      }
    } catch {
      return undefined;
    }
    return undefined;
  }

  function scheduleDebouncedSync(sessionId) {
    const now = Date.now();
    if (now - lastBgSyncAt < 20000) return;
    lastBgSyncAt = now;
    callDaemonJson(daemonUrl, 'POST', '/sync', {
      body: { force: false, session_id: sessionId || undefined },
      timeoutMs: 15000,
    }).catch(() => {});
  }

  // Trigger background daemon check/start immediately on host boot
  ensureDaemon().catch(() => {});

  // Capture agents service when available to resolve session CWD for local/global arbitration
  try {
    ctx.inject?.(['agents'], (scope) => {
      agentsService = scope.agents || null;
      scope.effect?.(() => () => { agentsService = null; }, 'dsh-memgraph: agents tracker');
    });
  } catch { /* optional */ }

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

  // 2. Universal Push Memory Retrieval via `llm/stream` (works in 聊天模式, 标准模式, Wish, ALL presets!)
  if (autoInject) {
    const injectedOptions = new WeakSet();
    const attachLlmHook = (scope) => {
      const llm = scope?.llm || ctx.get?.('llm');
      if (!llm || typeof llm.stream !== 'function' || typeof scope.on !== 'function') return;

      const off = scope.on('llm/stream', (options, next) => {
        if (!options || injectedOptions.has(options) || isAuxiliaryLlmCall(options)) {
          return next();
        }
        const userQuery = extractLatestUserQuery(options.messages);
        if (!userQuery) return next();

        const sessionId = options.sessionId ? String(options.sessionId) : undefined;
        const cwd = options.cwd || resolveSessionCwd(sessionId);

        return (async function* () {
          let stream = null;
          try {
            const ok = await ensureDaemon();
            if (ok && !options.signal?.aborted) {
              const reqId = `dsh-push-${randomUUID().slice(0, 8)}`;
              const [qResp, dResp] = await Promise.all([
                callDaemonJson(daemonUrl, 'POST', '/query', {
                  body: {
                    query: userQuery.slice(0, 1000),
                    session_id: sessionId,
                    request_id: reqId,
                    cwd,
                    top_k: 6,
                    hydrate: false,
                  },
                  requestId: reqId,
                  signal: options.signal,
                  timeoutMs: 4000,
                }),
                callDaemonJson(daemonUrl, 'GET', '/days', {
                  signal: options.signal,
                  timeoutMs: 2500,
                }).catch(() => ({ status: 200, data: [] })),
              ]);

              const memoryBlock = formatMemoryContextBlock(qResp.data, dResp.data);
              if (memoryBlock && !options.signal?.aborted) {
                const enhanced = {
                  ...options,
                  system: appendSystemPrompt(options.system, memoryBlock),
                };
                injectedOptions.add(enhanced);
                stream = llm.stream(enhanced);
              }
            }
          } catch (err) {
            if (options.signal?.aborted) {
              throw options.signal.reason instanceof Error ? options.signal.reason : err;
            }
            ctx.logger?.warn?.(`[dsh-memgraph] push memory retrieval skipped: ${String(err?.message ?? err)}`);
          }

          if (!stream) {
            stream = next();
          }

          try {
            for await (const chunk of stream) {
              yield chunk;
            }
          } finally {
            // Schedule debounced background sync after turn finishes so new memories enter the graph
            scheduleDebouncedSync(sessionId);
          }
        })();
      });

      if (typeof scope.effect === 'function') {
        scope.effect(() => off, 'dsh-memgraph: universal llm/stream push memory hook');
      } else if (typeof off === 'function') {
        ctx.on?.('dispose', off);
      }
    };

    try {
      ctx.inject?.(['llm'], attachLlmHook);
    } catch { /* optional */ }
  }

  // 3. Register native DSH Agent tools — try direct `ctx.get('tools')` FIRST, then `ctx.inject(['tools'])`
  let toolsRegistered = false;
  const registerToolsOn = (toolsService) => {
    if (toolsRegistered || !toolsService || typeof toolsService.register !== 'function') return;
    toolsRegistered = true;
    const disposers = [];
    for (const spec of TOOL_SPECS) {
      try {
        const off = toolsService.register({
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
  };

  try {
    const directTools = ctx.get?.('tools');
    if (directTools) registerToolsOn(directTools);
  } catch { /* ignore */ }
  if (!toolsRegistered) {
    try {
      ctx.inject?.(['tools'], (scope) => registerToolsOn(scope?.tools || ctx.get?.('tools')));
    } catch { /* ignore */ }
  }

  ctx.on?.('dispose', () => {
    if (spawnedChild && !spawnedChild.killed) {
      try { spawnedChild.kill(); } catch { /* noop */ }
      spawnedChild = null;
    }
  });
}

export default { name, apply };

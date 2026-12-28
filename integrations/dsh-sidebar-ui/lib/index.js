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
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomUUID } from 'node:crypto';

export const name = 'dsh-memgraph';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const PLUGIN_ROOT = resolve(__dirname, '..', '..', '..');
const DEFAULT_PLUGIN_DATA_DIR = join(PLUGIN_ROOT, 'data');
const DEFAULT_CONFIG_PATH = join(DEFAULT_PLUGIN_DATA_DIR, 'dsh-memgraph.config.json');

const DSH_HOME = process.env.DSH_HOME
  || join(process.env.USERPROFILE || process.env.HOME || homedir(), '.dsh');

function resolvePythonBin(config) {
  if (config?.pythonPath && existsSync(config.pythonPath)) return config.pythonPath;
  if (process.env.DSH_MEMGRAPH_PYTHON && existsSync(process.env.DSH_MEMGRAPH_PYTHON)) {
    return process.env.DSH_MEMGRAPH_PYTHON;
  }
  const candidates = [
    join(PLUGIN_ROOT, 'runtime', 'python', 'python.exe'),
    join(DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe'),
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
  if (options?.purpose === 'dsh-memgraph' || options?.purpose === 'session-title') {
    return true;
  }
  const sysText = extractTextContent(options?.system);
  if (/generate a concise.*title|session title|summarize the conversation/i.test(sysText)) {
    return true;
  }
  // Skip internal sub-prompts already marked by memgraph
  if (sysText.includes('<dsh-memgraph-memory>')) return true;
  return false;
}

const KIND_LABELS = {
  task: '工作记录',
  decision: '技术决策',
  discussion: '技术讨论',
  preference: '长期偏好',
  constraint: '负向约束/避坑',
};

function parseJsonObjectLoose(rawText) {
  const text = String(rawText || '').trim();
  if (!text) return null;
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) return obj;
  } catch { /* try fence */ }
  const fence = text.match(/```(?:json)?\s*([\s\S]*?)```/i);
  if (fence) {
    try {
      const obj = JSON.parse(fence[1].trim());
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) return obj;
    } catch { /* try brace slice */ }
  }
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  if (start >= 0 && end > start) {
    try {
      const obj = JSON.parse(text.slice(start, end + 1));
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) return obj;
    } catch { /* give up */ }
  }
  return null;
}

function formatJudgedMemoryBlock(judged) {
  if (!judged || judged.inject !== true) return '';
  const status = String(judged.status || 'grounded');
  const prefs = Array.isArray(judged.preferences) ? judged.preferences.filter((x) => String(x || '').trim()) : [];
  const items = Array.isArray(judged.memories) ? judged.memories.filter((x) => x && String(x.summary || '').trim()) : [];
  const relatedPaths = Array.isArray(judged.related_paths)
    ? [...new Set(judged.related_paths.map((p) => String(p || '').trim()).filter(Boolean))].slice(0, 6)
    : [];
  const note = String(judged.note || '').trim();

  if (status === 'empty_for_time_window' || status === 'no_relevant_hit') {
    if (!note && items.length === 0) return '';
    return [
      `<dsh-memgraph-memory status="${status}">`,
      `[记忆检索结果] ${note || '本机记忆图谱中未检索到与当前提问直接相关的历史记录。'}`,
      '[使用说明] 请如实告知未查到相关记录，不要用无关历史记录凑数或编造。',
      '</dsh-memgraph-memory>',
    ].join('\n');
  }

  if (prefs.length === 0 && items.length === 0 && !note) return '';

  const lines = [
    `<dsh-memgraph-memory status="${status}">`,
    '[参考边界] 以下为本机历史会话摘录（仅供参考，不代表已确认事实；若需核实细节可调用 memory_detail 查看原文）。',
  ];
  if (prefs.length > 0) {
    lines.push('\n### 长期偏好');
    prefs.slice(0, 5).forEach((p) => lines.push(`- ${String(p).trim()}`));
  }
  if (items.length > 0) {
    lines.push('\n### 相关历史摘录');
    items.slice(0, 6).forEach((m, idx) => {
      const meta = [m.day, m.kind, m.attribution].filter(Boolean).join(' | ');
      const prefix = meta ? `[${meta}] ` : '';
      const idTag = m.event_id ? ` [id=${m.event_id}]` : '';
      const src = m.source ? ` (溯源: ${m.source})` : '';
      lines.push(`${idx + 1}. ${prefix}${String(m.summary).trim()}${idTag}${src}`);
    });
  }
  if (relatedPaths.length > 0) {
    lines.push(`\n### 相关本地路径\n${relatedPaths.map((p) => `- ${p}`).join('\n')}`);
  }
  if (note) {
    lines.push(`\n[补充说明] ${note}`);
  }
  lines.push('</dsh-memgraph-memory>');
  return lines.join('\n');
}

function formatFallbackMemoryBlock(queryRes, gateError = null) {
  const decision = queryRes?.decision || {};
  const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
  const hits = (Array.isArray(queryRes?.hits) ? queryRes.hits : []).filter(
    (h) => h && h.node_type !== 'community',
  );

  const errMsg = gateError ? String(gateError?.message ?? gateError) : '';
  const isTimeout = /timeout|abort/i.test(errMsg);
  const statusTag = isTimeout ? 'auxiliary_timeout' : 'auxiliary_error';

  // If explicit date window was detected, still return grounded fallback + warning if gate failed
  if (detectedDays.length > 0) {
    if (hits.length === 0) {
      return [
        '<dsh-memgraph-memory status="empty_for_time_window">',
        `[记忆检索结果] 在本地记忆图谱中按时间窗口 [${detectedDays.join(', ')}] 检索，命中 0 条记录。`,
        errMsg ? `[插件提示] 辅助裁决模型本次未返回（${errMsg}），已降级为时间窗口直出。` : '',
        '[使用说明] 请如实告知用户未查到该日期记录，不要拿其他日期凑数。',
        '</dsh-memgraph-memory>',
      ].filter(Boolean).join('\n');
    }

    const lines = [
      `<dsh-memgraph-memory status="grounded_time_window" days="${detectedDays.join(',')}">`,
      `[参考边界] 以下为时间窗口 [${detectedDays.join(', ')}] 的历史会话摘录（仅供参考，非已确认结论）：`,
    ];
    if (errMsg) {
      lines.push(`[插件提示] 辅助裁决模型本次未返回（${errMsg}），已降级为时间窗口直出。`);
    }
    hits.slice(0, 5).forEach((h, idx) => {
      const kind = KIND_LABELS[h.event_kind] || h.node_type || '记录';
      const meta = [h.day, kind, h.source_turns ? `${h.source_turns}轮` : ''].filter(Boolean).join(' | ');
      const summary = String(h.summary || h.title || '').replace(/\s+/g, ' ').slice(0, 220);
      const prov = Array.isArray(h.provenance) && h.provenance[0]
        ? ` (溯源: ${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''})`
        : '';
      lines.push(`${idx + 1}. [${meta}] ${h.title}: ${summary}${prov}`);
    });
    lines.push('</dsh-memgraph-memory>');
    return lines.join('\n');
  }

  // No explicit date window, and auxiliary model timed out / failed -> emit explicit status notice
  if (errMsg) {
    return [
      `<dsh-memgraph-memory status="${statusTag}">`,
      `[记忆插件状态异常] 本轮 dsh-memgraph 辅助裁决模型${isTimeout ? '响应超时' : '调用失败'}（${errMsg}），未能完成历史记忆筛选与注入。`,
      '[处理说明]',
      '1. 如果用户正在询问历史工作、过往项目或跨会话记忆，请明确告知用户：“本机记忆插件辅助模型响应超时/异常，本轮未能加载历史记忆，请重试（或在支持工具的模式下主动调用 memory_days / memory_query 查询）”，切勿回答“没有记忆插件”或“无法访问历史”。',
      '2. 如果用户的问题与历史记忆无关，请直接正常回答，无需提及本提示。',
      '</dsh-memgraph-memory>',
    ].join('\n');
  }

  return '';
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
      const res = await callDaemonJson(daemonUrl, 'POST', '/query', {
        body: { ...args, session_id: sessionId, request_id: reqId },
        requestId: reqId,
        signal: exec?.signal,
      });
      // Unify hygiene with auto-injection: strip misleading heuristic `confidence` and noisy keyword-only community nodes
      if (res?.data && Array.isArray(res.data.hits)) {
        res.data = {
          ...res.data,
          hits: res.data.hits
            .filter((h) => h && !(h.node_type === 'community' && String(h.summary || '').includes('核心关键词：')))
            .map((h) => {
              const cleaned = { ...h };
              delete cleaned.confidence;
              return cleaned;
            }),
        };
      }
      return res;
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
      const res = await callDaemonJson(daemonUrl, 'GET', path, { signal: exec?.signal });
      if (Array.isArray(res.data)) {
        return {
          status: res.status,
          data: {
            count: res.data.length,
            days: res.data,
          },
        };
      }
      return res;
    },
  },
  {
    name: 'memory_projects',
    description: 'List detected workspace projects with their local paths, README/manifest summaries, and cross-day longitudinal event timelines.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {},
    },
    async invoke(daemonUrl, _args, exec) {
      return callDaemonJson(daemonUrl, 'GET', '/projects', { signal: exec?.signal });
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
  const configPath = String(config.configPath || DEFAULT_CONFIG_PATH);
  const autoStart = config.autoStartDaemon !== false;
  const autoInject = config.autoInjectMemory !== false;
  const pythonBin = resolvePythonBin(config);

  let spawnedChild = null;
  let ensurePromise = null;
  let bgSyncTimer = null;
  let bgSyncInFlight = false;
  let agentsService = null;
  let llmService = null;
  let auxiliaryModelService = null;
  let lastObservedRoute = null;
  const sessionRoutes = new Map();
  const turnMemoryCache = new Map();
  const registeredCwds = new Set();
  const injectedOptions = new WeakSet();

  // Ephemeral localhost-only OpenAI-compatible bridge forwarding Python LLM calls to DSH session/default model
  const bridgeToken = randomUUID();
  let bridgeServer = null;
  let bridgePort = null;

  function resolveSessionModelRoute(preferredRoute = null, sessionId = null) {
    // 1. Exact route of the current active session call
    if (preferredRoute?.provider && preferredRoute?.model) {
      return { provider: preferredRoute.provider, model: preferredRoute.model };
    }
    // 2. Last observed route for this specific session
    if (sessionId && sessionRoutes.has(String(sessionId))) {
      return sessionRoutes.get(String(sessionId));
    }
    // 3. Most recently used session model across DSH
    if (lastObservedRoute?.provider && lastObservedRoute?.model) {
      return lastObservedRoute;
    }
    // 4. Cold-boot fallback (before any session turn) to DSH auxiliaryModel config
    try {
      const sel = auxiliaryModelService?.config?.model?.get?.();
      if (sel && typeof sel === 'object' && sel.provider && sel.model) {
        return { provider: sel.provider, model: sel.model };
      }
    } catch { /* ignore */ }
    return null;
  }

  async function callDshAuxiliaryLlm({
    system,
    userContent,
    maxTokens = 2048,
    timeoutMs = 45000,
    signal,
    preferredRoute = null,
    sessionId = null,
  }) {
    const llm = llmService || ctx.get?.('llm');
    const route = resolveSessionModelRoute(preferredRoute, sessionId);
    if (!llm || !route) {
      throw new Error('DSH session LLM route is not ready');
    }

    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(new Error(`Auxiliary LLM timeout (${timeoutMs}ms)`)), timeoutMs);
    const onParentAbort = () => ctrl.abort(signal?.reason || new Error('Aborted'));
    if (signal) {
      if (signal.aborted) {
        clearTimeout(timer);
        throw signal.reason || new Error('Aborted');
      }
      signal.addEventListener('abort', onParentAbort, { once: true });
    }

    try {
      const cappedMaxTokens = Math.min(Math.max(256, Number(maxTokens) || 2048), 8192);
      const messages = [
        {
          role: 'user',
          content: [{ type: 'text', text: String(userContent || '') }],
          source: { kind: 'dsh-memgraph' },
        },
      ];

      let streamIter;
      if (typeof llm.prepareCall === 'function') {
        const prepared = await llm.prepareCall(
          { provider: route.provider, model: route.model, maxTokens: cappedMaxTokens },
          ctrl.signal,
          (controls, info) => {
            const levels = info?.reasoning?.efforts;
            if (Array.isArray(levels) && levels.length > 0 && levels[0]?.id) {
              return { ...controls, reasoningEffort: levels[0].id };
            }
            return controls;
          },
        );
        const callOpts = {
          ...prepared.config,
          messages,
          system: system || undefined,
          purpose: 'dsh-memgraph',
          signal: ctrl.signal,
        };
        injectedOptions.add(callOpts);
        streamIter = prepared.stream(callOpts);
      } else {
        const callOpts = {
          provider: route.provider,
          model: route.model,
          maxTokens: cappedMaxTokens,
          messages,
          system: system || undefined,
          purpose: 'dsh-memgraph',
          signal: ctrl.signal,
        };
        injectedOptions.add(callOpts);
        streamIter = llm.stream(callOpts);
      }

      let accText = '';
      let fallbackBlockText = '';
      let lastUsage = null;
      for await (const chunk of streamIter) {
        if (!chunk || typeof chunk !== 'object') continue;
        if (chunk.type === 'text-delta' && typeof chunk.text === 'string') {
          accText += chunk.text;
        } else if (chunk.type === 'block-end' && chunk.block?.type === 'text' && typeof chunk.block.text === 'string') {
          fallbackBlockText += chunk.block.text;
        } else if (chunk.type === 'usage' && chunk.usage && typeof chunk.usage === 'object') {
          lastUsage = chunk.usage;
        } else if (chunk.type === 'finish' && (chunk.reason?.kind === 'error' || chunk.reason?.kind === 'aborted')) {
          throw new Error(chunk.reason?.failure?.message || `Auxiliary LLM finished with ${chunk.reason?.kind}`);
        }
      }
      const inTok = Number(lastUsage?.inputTokens ?? lastUsage?.promptTokens ?? 0) || 0;
      const outTok = Number(lastUsage?.outputTokens ?? lastUsage?.completionTokens ?? 0) || 0;
      const crTok = Number(lastUsage?.cacheReadTokens ?? 0) || 0;
      const cwTok = Number(lastUsage?.cacheWriteTokens ?? 0) || 0;
      const totTok = Number(lastUsage?.totalTokens ?? 0) || (inTok + outTok + crTok + cwTok);
      return {
        text: (accText || fallbackBlockText).trim(),
        model: `${route.provider}/${route.model}`,
        usage: {
          input_tokens: inTok,
          output_tokens: outTok,
          cache_read_tokens: crTok,
          cache_write_tokens: cwTok,
          total_tokens: totTok,
        },
      };
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', onParentAbort);
    }
  }

  function ensureLlmBridge() {
    if (bridgeServer && bridgePort) return Promise.resolve(bridgePort);
    return new Promise((resolve) => {
      const server = http.createServer((req, res) => {
        if (req.method !== 'POST' || !req.url?.startsWith('/v1/chat/completions')) {
          res.writeHead(404, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: 'not found' }));
          return;
        }
        const auth = String(req.headers.authorization || '');
        if (auth !== `Bearer ${bridgeToken}`) {
          res.writeHead(401, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: 'unauthorized' }));
          return;
        }
        const chunks = [];
        req.on('data', (c) => chunks.push(c));
        req.on('end', async () => {
          try {
            const payload = JSON.parse(Buffer.concat(chunks).toString('utf-8'));
            const msgs = Array.isArray(payload.messages) ? payload.messages : [];
            const sysParts = [];
            const userParts = [];
            for (const m of msgs) {
              if (!m) continue;
              const txt = extractTextContent(m.content);
              if (!txt) continue;
              if (m.role === 'system') sysParts.push(txt);
              else userParts.push(txt);
            }
            const reqSessionId = String(req.headers['x-dsh-session-id'] || '').trim() || null;
            const result = await callDshAuxiliaryLlm({
              system: sysParts.join('\n\n'),
              userContent: userParts.join('\n\n'),
              maxTokens: payload.max_tokens || 2048,
              timeoutMs: 55000,
              sessionId: reqSessionId,
            });
            const u = result.usage || {};
            res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({
              id: `dsh-aux-${randomUUID().slice(0, 8)}`,
              object: 'chat.completion',
              model: result.model || 'dsh-auxiliary',
              choices: [{ index: 0, message: { role: 'assistant', content: result.text }, finish_reason: 'stop' }],
              usage: {
                prompt_tokens: u.input_tokens || 0,
                completion_tokens: u.output_tokens || 0,
                input_tokens: u.input_tokens || 0,
                output_tokens: u.output_tokens || 0,
                cache_read_tokens: u.cache_read_tokens || 0,
                cache_write_tokens: u.cache_write_tokens || 0,
                total_tokens: u.total_tokens || 0,
              },
            }));
          } catch (err) {
            res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ error: { message: String(err?.message ?? err) } }));
          }
        });
      });
      server.on('error', () => resolve(null));
      server.listen(0, '127.0.0.1', () => {
        const addr = server.address();
        bridgeServer = server;
        bridgePort = typeof addr === 'object' && addr ? addr.port : null;
        resolve(bridgePort);
      });
    });
  }

  async function ensureDaemon() {
    if (await probeHealth(daemonUrl)) return true;
    if (!autoStart) return false;
    if (ensurePromise) return ensurePromise;

    ensurePromise = (async () => {
      try {
        const portNum = await ensureLlmBridge();
        const u = new URL(daemonUrl);
        const host = u.hostname || '127.0.0.1';
        const port = u.port || '18765';
        const args = ['-m', 'dsh_memgraph'];
        if (existsSync(configPath)) {
          args.push('--config', configPath);
        }
        args.push('serve', '--host', host, '--port', String(port));

        const childEnv = {
          ...process.env,
          DSH_MEMGRAPH_DEFAULT_DATA_DIR: DEFAULT_PLUGIN_DATA_DIR,
        };
        if (portNum) {
          childEnv.DSH_MEMGRAPH_LLM_ENABLED = '1';
          childEnv.DSH_MEMGRAPH_API_BASE = `http://127.0.0.1:${portNum}/v1`;
          childEnv.DSH_MEMGRAPH_API_KEY = bridgeToken;
          childEnv.DSH_MEMGRAPH_LLM_MODEL = 'dsh-auxiliary';
        }

        const child = spawn(pythonBin, args, {
          stdio: 'ignore',
          windowsHide: true,
          env: childEnv,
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

  const idleSyncDelayMs = Math.max(2000, Number(config.idleSyncDelayMs) || 8000);

  function cancelPendingBgSync() {
    if (bgSyncTimer) {
      clearTimeout(bgSyncTimer);
      bgSyncTimer = null;
    }
  }

  function scheduleDebouncedSync(sessionId) {
    // Letta sleep-time style trailing idle debounce: wait until conversation is idle,
    // coalescing rapid multi-turn exchanges into one fast incremental delta sync.
    cancelPendingBgSync();
    bgSyncTimer = setTimeout(() => {
      bgSyncTimer = null;
      if (bgSyncInFlight) return;
      bgSyncInFlight = true;
      callDaemonJson(daemonUrl, 'POST', '/sync', {
        body: { force: false, session_id: sessionId || undefined },
        timeoutMs: 60000,
      })
        .catch(() => {})
        .finally(() => {
          bgSyncInFlight = false;
        });
    }, idleSyncDelayMs);
  }

  // Trigger background daemon check/start immediately on host boot
  ensureDaemon().catch(() => {});

  // Capture auxiliaryModel & agents services when available
  try {
    ctx.inject?.(['auxiliaryModel'], (scope) => {
      auxiliaryModelService = scope.auxiliaryModel || ctx.get?.('auxiliaryModel') || null;
      scope.effect?.(() => () => { auxiliaryModelService = null; }, 'dsh-memgraph: auxiliaryModel tracker');
    });
  } catch { /* optional */ }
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
      '/settings',
      '/settings/data-dir',
      '/token-usage',
      '/token-usage/record',
      '/token-usage/reset',
      '/projects',
      '/preferences',
      '/watch-roots/register',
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

  // 2. Model-Driven Push Memory Gate via `llm/stream` (2-stage Progressive Disclosure + related_paths)
  async function fetchDrillDownRecords(drillReq, signal) {
    const expanded = [];
    const reqDays = Array.isArray(drillReq?.days) ? drillReq.days.slice(0, 3) : [];
    const reqQueries = Array.isArray(drillReq?.queries) ? drillReq.queries.slice(0, 3) : [];
    const reqEvents = Array.isArray(drillReq?.event_ids) ? drillReq.event_ids.slice(0, 3) : [];
    const includeInvalidated = Boolean(drillReq?.include_invalidated);

    for (const day of reqDays) {
      const d = String(day || '').trim();
      if (!d) continue;
      try {
        const res = await callDaemonJson(daemonUrl, 'GET', `/days?day=${encodeURIComponent(d)}`, {
          signal,
          timeoutMs: 2500,
        });
        const events = Array.isArray(res.data?.events) ? res.data.events : [];
        for (const ev of events.slice(0, 6)) {
          expanded.push({
            event_id: ev.event_id,
            day: ev.day,
            kind: KIND_LABELS[ev.event_kind] || ev.event_kind || '记录',
            title: String(ev.title || '').slice(0, 140),
            summary: String(ev.summary || '').replace(/\s+/g, ' ').slice(0, 420),
            decisions: Array.isArray(ev.decisions) ? ev.decisions.slice(0, 4) : [],
            related_paths: Array.isArray(ev.related_paths) ? ev.related_paths.slice(0, 4) : [],
            source: Array.isArray(ev.provenance) && ev.provenance[0]
              ? `${ev.provenance[0].source_path}${ev.provenance[0].start_line ? `:L${ev.provenance[0].start_line}` : ''}`
              : null,
          });
        }
      } catch { /* ignore single day failure */ }
    }

    for (const q of reqQueries) {
      const qs = String(q || '').trim();
      if (!qs) continue;
      try {
        const res = await callDaemonJson(daemonUrl, 'POST', '/query', {
          body: {
            query: qs.slice(0, 300),
            top_k: 5,
            hydrate: false,
            include_invalidated: includeInvalidated,
          },
          signal,
          timeoutMs: 3000,
        });
        const hits = Array.isArray(res.data?.hits) ? res.data.hits : [];
        for (const h of hits.filter((x) => x && x.node_type !== 'community').slice(0, 5)) {
          expanded.push({
            event_id: h.node_id,
            day: h.day || null,
            kind: KIND_LABELS[h.event_kind] || h.node_type || '记录',
            title: String(h.title || '').slice(0, 140),
            summary: String(h.summary || '').replace(/\s+/g, ' ').slice(0, 360),
            related_paths: Array.isArray(h.related_paths) ? h.related_paths.slice(0, 4) : [],
            source: Array.isArray(h.provenance) && h.provenance[0]
              ? `${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''}`
              : null,
          });
        }
      } catch { /* ignore */ }
    }

    for (const eid of reqEvents) {
      const id = String(eid || '').trim();
      if (!id) continue;
      try {
        const res = await callDaemonJson(
          daemonUrl,
          'GET',
          `/detail?event_id=${encodeURIComponent(id)}&context_lines=2`,
          { signal, timeoutMs: 2500 },
        );
        if (res.data?.found && res.data?.event) {
          const ev = res.data.event;
          const rawSnippet = Array.isArray(res.data.snippets) && res.data.snippets[0]?.raw_content
            ? String(res.data.snippets[0].raw_content).slice(0, 600)
            : '';
          expanded.push({
            event_id: ev.event_id,
            day: ev.day,
            kind: KIND_LABELS[ev.event_kind] || '记录',
            title: String(ev.title || '').slice(0, 140),
            summary: String(ev.summary || '').replace(/\s+/g, ' ').slice(0, 420),
            decisions: Array.isArray(ev.decisions) ? ev.decisions.slice(0, 4) : [],
            related_paths: Array.isArray(ev.related_paths) ? ev.related_paths.slice(0, 4) : [],
            raw_excerpt: rawSnippet || undefined,
          });
        }
      } catch { /* ignore */ }
    }
    return expanded;
  }

  function reportLayerTokenUsage(layer, usage, model, sessionId) {
    if (!usage) return;
    callDaemonJson(daemonUrl, 'POST', '/token-usage/record', {
      body: {
        layer,
        model: model || undefined,
        session_id: sessionId || undefined,
        input_tokens: usage.input_tokens || 0,
        output_tokens: usage.output_tokens || 0,
        cache_read_tokens: usage.cache_read_tokens || 0,
        cache_write_tokens: usage.cache_write_tokens || 0,
        total_tokens: usage.total_tokens || 0,
      },
      timeoutMs: 2000,
    }).catch(() => {});
  }

  function estimateTokensFromText(text) {
    const s = String(text || '');
    if (!s) return 0;
    const cjk = (s.match(/[\u4e00-\u9fff]/g) || []).length;
    const other = s.length - cjk;
    return Math.ceil(cjk * 0.7 + other * 0.28);
  }

  async function judgeAndFormatMemory(userQuery, queryRes, daysList, projectsList, preferencesList, signal, sessionId, sessionRoute = null) {
    const decision = queryRes?.decision || {};
    const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
    const candidates = (Array.isArray(queryRes?.hits) ? queryRes.hits : [])
      .filter((h) => h && h.node_type !== 'community')
      .slice(0, 6)
      .map((h) => {
        const temporalClaims = (Array.isArray(h.related_nodes) ? h.related_nodes : [])
          .filter((rn) => rn && rn.predicate)
          .slice(0, 4)
          .map((rn) => ({
            predicate: rn.predicate,
            target: rn.label,
            valid_at: rn.valid_at || null,
            invalid_at: rn.invalid_at || null,
          }));
        return {
          event_id: h.node_id || null,
          day: h.day || null,
          kind: KIND_LABELS[h.event_kind] || h.node_type || '记录',
          title: String(h.title || '').slice(0, 100),
          summary: String(h.summary || '').replace(/\s+/g, ' ').slice(0, 220),
          decisions: Array.isArray(h.decisions) ? h.decisions.slice(0, 3) : undefined,
          temporal_claims: temporalClaims.length ? temporalClaims : undefined,
          related_paths: Array.isArray(h.related_paths) ? h.related_paths.slice(0, 3) : [],
          source: Array.isArray(h.provenance) && h.provenance[0]
            ? `${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''}`
            : null,
        };
      });
    const dayCoverage = (Array.isArray(daysList) ? daysList : [])
      .filter((d) => Array.isArray(d.events) && d.events.length > 0)
      .slice(0, 20)
      .map((d) => ({
        day: d.day,
        overview: String(d.overview || '').slice(0, 110),
      }));
    const projectCoverage = (Array.isArray(projectsList) ? projectsList : [])
      .slice(0, 12)
      .map((p) => ({
        name: p.name,
        path: p.path,
        summary: String(p.summary || '').slice(0, 140),
        event_count: p.event_count || 0,
      }));
    const standingPrefs = (Array.isArray(preferencesList) ? preferencesList : [])
      .slice(0, 12)
      .map((p) => ({
        event_id: p.event_id,
        kind: KIND_LABELS[p.event_kind] || p.event_kind,
        title: String(p.title || '').slice(0, 80),
        summary: String(p.summary || '').slice(0, 160),
      }));

    if (candidates.length === 0 && detectedDays.length === 0 && dayCoverage.length === 0 && projectCoverage.length === 0 && standingPrefs.length === 0) {
      return '';
    }

    const baseRules = [
      '你是 dsh-memgraph 的记忆注入裁决模型。你的任务是判断“用户的本轮提问”是否真正需要参考“候选历史记忆”、“常驻偏好/避坑约束”或“本机历史目录”。',
      '请严格遵守：',
      '1. 如果用户的问题与本机历史任务/项目无关（例如通用编程问答、闲聊），必须返回 {"inject": false}，绝不凑数！',
      '2. 如果用户在询问宏观历史盘点（例如“在这台电脑上做过哪些工作/最近做了什么项目”），即使 candidates 为空，也必须结合 indexed_days_overview 与 indexed_projects 归纳出真实做过的工作与时间范围（必要时可用 need_more 展开重点日期），绝不能返回 inject=false！',
      '3. 如果用户明确询问某个具体日期或历史事项，而候选与目录中都没有匹配记录，返回 {"inject": true, "status": "empty_for_time_window" 或 "no_relevant_hit", "note": "如实说明未查到，并简述当前记忆覆盖范围"}。',
      '4. 如果确实相关，挑选最相关的 1~6 条，去重后精炼重写：',
      '   - 禁止输出任何“置信度”数字；',
      '   - 在 attribution 中明确标注来源主体（如“用户要求”、“技术决策”、“工具实测结果”、“助手处理记录”）；',
      '   - 优先体现最新状态演进（注意检查 decisions 与 temporal_claims 中的 invalid_at，如旧缺陷已被修复或旧方案已失效请明确标出）；',
      '   - 每条记忆尽量保留原始 event_id（便于主模型调用 memory_detail 深查原文）；',
      '   - 将与本轮相关的长期偏好与负向避坑约束（standing_preferences_and_constraints）单独放进 preferences，普通历史放进 memories，项目目录放进 related_paths。',
    ];

    const stage1SystemPrompt = [
      ...baseRules,
      '5. 【自主决定是否需要补充钻取（不限于日期）】由你自行判断现有 candidates 是否足以完整、准确地回应用户。',
      '   以下任意情况，你都可以先发起一次补充钻取（返回 {"need_more": true, ...}）：',
      '   - 换词/多角度补充检索（queries，最多 3 个）：例如用户措辞与历史术语不同、需追查某项目/组件/缺陷的后续修复状态或关联方案；',
      '   - 展开某条候选事件的完整摘要与原始对话切片（event_ids，最多 3 个）：例如候选摘要过短、缺少关键参数/代码路径/结论细节；',
      '   - 按日期展开某天完整记录（days，最多 3 天）：例如目录中某天可能包含相关进展；',
      '   - 如需回溯已被推翻的历史旧方案，可附加 "include_invalidated": true。',
      '   注意：如果当前信息已足够、或本轮根本不需要历史记忆，请直接给出最终结果，不要无谓触发 need_more。',
      '   钻取格式：{"need_more": true, "queries": [str], "event_ids": [str], "days": ["YYYY-MM-DD"], "include_invalidated": bool}',
      '否则直接返回最终 JSON：',
      '{"inject": bool, "status": "grounded"|"empty_for_time_window"|"no_relevant_hit", "preferences": [str], "memories": [{"event_id": str|null, "day": str, "kind": str, "attribution": str, "summary": str, "source": str|null}], "related_paths": [str], "note": str}',
    ].join('\n');

    const stage2SystemPrompt = [
      ...baseRules,
      '你已经拿到展开后的完整记录（expanded_records），请直接给出最终综合判断，禁止再返回 need_more。',
      '仅返回 JSON：',
      '{"inject": bool, "status": "grounded"|"empty_for_time_window"|"no_relevant_hit", "preferences": [str], "memories": [{"event_id": str|null, "day": str, "kind": str, "attribution": str, "summary": str, "source": str|null}], "related_paths": [str], "note": str}',
    ].join('\n');

    let gateError = null;
    try {
      const res1 = await callDshAuxiliaryLlm({
        system: stage1SystemPrompt,
        userContent: JSON.stringify({
          user_query: userQuery,
          detected_days: detectedDays,
          candidates,
          indexed_days_overview: dayCoverage,
          indexed_projects: projectCoverage,
          standing_preferences_and_constraints: standingPrefs,
        }),
        maxTokens: 900,
        timeoutMs: 15000,
        signal,
        preferredRoute: sessionRoute,
        sessionId,
      });
      reportLayerTokenUsage('L4_push_gate_s1', res1.usage, res1.model, sessionId);
      const judged1 = parseJsonObjectLoose(res1.text);
      if (judged1 && judged1.need_more === true && !signal?.aborted) {
        const expanded = await fetchDrillDownRecords(judged1, signal);
        if (expanded.length > 0 && !signal?.aborted) {
          const res2 = await callDshAuxiliaryLlm({
            system: stage2SystemPrompt,
            userContent: JSON.stringify({
              user_query: userQuery,
              detected_days: detectedDays,
              candidates,
              expanded_records: expanded,
            }),
            maxTokens: 1100,
            timeoutMs: 15000,
            signal,
            preferredRoute: sessionRoute,
            sessionId,
          });
          reportLayerTokenUsage('L4_push_gate_s2', res2.usage, res2.model, sessionId);
          const judged2 = parseJsonObjectLoose(res2.text);
          if (judged2 && typeof judged2.inject === 'boolean') {
            return formatJudgedMemoryBlock(judged2);
          }
        }
      }
      if (judged1 && typeof judged1.inject === 'boolean') {
        return formatJudgedMemoryBlock(judged1);
      }
      gateError = new Error('辅助裁决模型未返回有效 JSON 结果');
    } catch (err) {
      gateError = err;
      ctx.logger?.warn?.(`[dsh-memgraph] auxiliary memory gate fallback: ${String(err?.message ?? err)}`);
    }
    return formatFallbackMemoryBlock(queryRes, gateError);
  }

  if (autoInject) {
    const attachLlmHook = (scope) => {
      const llm = scope?.llm || ctx.get?.('llm');
      llmService = llm || llmService;
      if (!llm || typeof llm.stream !== 'function' || typeof scope.on !== 'function') return;

      const off = scope.on('llm/stream', (options, next) => {
        if (!options || injectedOptions.has(options) || isAuxiliaryLlmCall(options)) {
          return next();
        }
        const sessionId = options.sessionId ? String(options.sessionId) : undefined;
        const currentRoute = options.provider && options.model
          ? { provider: options.provider, model: options.model }
          : null;
        if (currentRoute) {
          lastObservedRoute = currentRoute;
          if (sessionId) sessionRoutes.set(sessionId, currentRoute);
        }
        const userQuery = extractLatestUserQuery(options.messages);
        if (!userQuery) return next();

        const cwd = options.cwd || resolveSessionCwd(sessionId);
        // Cancel pending idle sync while user is actively chatting
        cancelPendingBgSync();

        // Auto-register newly observed workspace cwd into watch_roots (once per cwd)
        if (cwd && !registeredCwds.has(cwd)) {
          registeredCwds.add(cwd);
          callDaemonJson(daemonUrl, 'POST', '/watch-roots/register', {
            body: { path: cwd },
            timeoutMs: 3000,
          }).catch(() => {});
        }

        // Prompt-cache-safe per-turn key: reuse the exact immutable memory block across multi-step tool loops
        const turnHash = createHash('sha1').update(userQuery.slice(0, 1000)).digest('hex').slice(0, 12);
        const turnKey = `${sessionId || 'anon'}::${turnHash}`;

        return (async function* () {
          let stream = null;
          try {
            if (turnMemoryCache.has(turnKey)) {
              const cachedBlock = turnMemoryCache.get(turnKey);
              if (cachedBlock && !options.signal?.aborted) {
                const enhanced = {
                  ...options,
                  system: appendSystemPrompt(options.system, cachedBlock),
                };
                injectedOptions.add(enhanced);
                stream = llm.stream(enhanced);
              }
            } else {
              const ok = await ensureDaemon();
              if (ok && !options.signal?.aborted) {
                const reqId = `dsh-push-${randomUUID().slice(0, 8)}`;
                const qResp = await callDaemonJson(daemonUrl, 'POST', '/query', {
                  body: {
                    query: userQuery.slice(0, 1000),
                    session_id: sessionId,
                    request_id: reqId,
                    cwd,
                    top_k: 8,
                    hydrate: false,
                  },
                  requestId: reqId,
                  signal: options.signal,
                  timeoutMs: 4000,
                });

                const hasStrictDays = Array.isArray(qResp.data?.decision?.detected_days)
                  && qResp.data.decision.detected_days.length > 0;
                const [dResp, pResp, prefResp] = await Promise.all([
                  hasStrictDays
                    ? Promise.resolve({ status: 200, data: [] })
                    : callDaemonJson(daemonUrl, 'GET', '/days', {
                        signal: options.signal,
                        timeoutMs: 2500,
                      }).catch(() => ({ status: 200, data: [] })),
                  callDaemonJson(daemonUrl, 'GET', '/projects', {
                    signal: options.signal,
                    timeoutMs: 2000,
                  }).catch(() => ({ status: 200, data: { projects: [] } })),
                  callDaemonJson(daemonUrl, 'GET', '/preferences', {
                    signal: options.signal,
                    timeoutMs: 2000,
                  }).catch(() => ({ status: 200, data: { preferences: [] } })),
                ]);

                const memoryBlock = await judgeAndFormatMemory(
                  userQuery.slice(0, 1000),
                  qResp.data,
                  dResp.data,
                  pResp.data?.projects || [],
                  prefResp.data?.preferences || [],
                  options.signal,
                  sessionId,
                  currentRoute,
                );
                // Cache immutable block for this user turn (preserves main-model Prompt Cache on tool continuations)
                turnMemoryCache.set(turnKey, memoryBlock || '');
                if (turnMemoryCache.size > 64) {
                  const oldest = turnMemoryCache.keys().next().value;
                  if (oldest !== undefined) turnMemoryCache.delete(oldest);
                }
                if (memoryBlock && !options.signal?.aborted) {
                  const estTok = estimateTokensFromText(memoryBlock);
                  reportLayerTokenUsage(
                    'L4_prompt_injection',
                    { input_tokens: estTok, output_tokens: 0, total_tokens: estTok },
                    'prompt-context',
                    sessionId,
                  );
                  const enhanced = {
                    ...options,
                    system: appendSystemPrompt(options.system, memoryBlock),
                  };
                  injectedOptions.add(enhanced);
                  stream = llm.stream(enhanced);
                }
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
              const val = res?.data;
              if (val === null || val === undefined) return { ok: true };
              if (Array.isArray(val)) return { count: val.length, items: val };
              if (typeof val !== 'object') return { value: val };
              return val;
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
    cancelPendingBgSync();
    if (bridgeServer) {
      try { bridgeServer.close(); } catch { /* noop */ }
      bridgeServer = null;
      bridgePort = null;
    }
    if (spawnedChild && !spawnedChild.killed) {
      try { spawnedChild.kill(); } catch { /* noop */ }
      spawnedChild = null;
    }
  });
}

export default { name, apply };

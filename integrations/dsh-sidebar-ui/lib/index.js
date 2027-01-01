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
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomUUID } from 'node:crypto';
import zlib from 'node:zlib';

export const name = 'dsh-memgraph';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const PKG_ROOT = resolve(__dirname, '..');
const PLUGIN_ROOT = resolve(__dirname, '..', '..', '..');
const IN_NODE_MODULES = PKG_ROOT.replace(/\\/g, '/').includes('/node_modules/');

const DSH_HOME = process.env.DSH_HOME
  || join(process.env.USERPROFILE || process.env.HOME || homedir(), '.dsh');

const DEFAULT_PLUGIN_DATA_DIR = IN_NODE_MODULES
  ? join(DSH_HOME, 'memgraph-data')
  : join(PLUGIN_ROOT, 'data');
const DEFAULT_CONFIG_PATH = join(DEFAULT_PLUGIN_DATA_DIR, 'dsh-memgraph.config.json');

function resolvePythonSrcPaths() {
  const candidates = [
    join(PKG_ROOT, 'py_src'),
    join(PLUGIN_ROOT, 'src'),
  ];
  return candidates.filter((p) => existsSync(join(p, 'dsh_memgraph')));
}

function isWindowsStoreStub(exePath) {
  return process.platform === 'win32' && /\\windowsapps\\python/i.test(String(exePath || ''));
}

export function resolvePythonBin(config) {
  if (config?.pythonPath && existsSync(config.pythonPath)) return config.pythonPath;
  if (process.env.DSH_MEMGRAPH_PYTHON && existsSync(process.env.DSH_MEMGRAPH_PYTHON)) {
    return process.env.DSH_MEMGRAPH_PYTHON;
  }
  const pyExe = process.platform === 'win32' ? 'python.exe' : 'python3';
  const candidates = [
    join(PKG_ROOT, 'runtime', 'python', pyExe),
    join(PLUGIN_ROOT, 'runtime', 'python', pyExe),
  ];

  // Dynamically discover DSH's own bundled Python relative to process.execPath (Electron or bundled Node)
  let walk = dirname(process.execPath);
  for (let depth = 0; depth < 6; depth += 1) {
    candidates.push(join(walk, 'python', pyExe));
    candidates.push(join(walk, 'python', 'bin', pyExe));
    candidates.push(join(walk, 'dependencies', 'python', pyExe));
    candidates.push(join(walk, 'dependencies', 'python', 'bin', pyExe));
    candidates.push(join(walk, 'resources', 'runtime', 'primary-runtime', 'dependencies', 'python', pyExe));
    candidates.push(join(walk, 'resources', 'runtime', 'primary-runtime', 'dependencies', 'python', 'bin', pyExe));
    const parent = dirname(walk);
    if (!parent || parent === walk) break;
    walk = parent;
  }

  candidates.push(
    join(DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', pyExe),
    join(DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'bin', pyExe),
  );

  if (process.platform === 'win32') {
    const localApp = process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local');
    candidates.push(
      join(localApp, 'Programs', 'DeepSeek Harness', 'resources', 'runtime', 'primary-runtime', 'dependencies', 'python', 'python.exe'),
      'D:\\Python314\\python.exe',
      'C:\\Python314\\python.exe',
      'C:\\Python313\\python.exe',
      'C:\\Python312\\python.exe',
    );
    const pyProgramsDir = join(localApp, 'Programs', 'Python');
    if (existsSync(pyProgramsDir)) {
      try {
        const subdirs = readdirSync(pyProgramsDir).filter((d) => /^Python3\d+$/i.test(d)).sort().reverse();
        for (const sub of subdirs) {
          candidates.push(join(pyProgramsDir, sub, 'python.exe'));
        }
      } catch { /* ignore */ }
    }
  } else {
    candidates.push('/usr/local/bin/python3', '/usr/bin/python3');
  }

  // Search explicit PATH entries while skipping broken Windows Store python.exe stubs
  const pathSep = process.platform === 'win32' ? ';' : ':';
  for (const dir of String(process.env.PATH || '').split(pathSep)) {
    const trimmed = dir.trim();
    if (!trimmed) continue;
    for (const binName of process.platform === 'win32' ? ['python.exe', 'python3.exe'] : ['python3', 'python']) {
      const full = join(trimmed, binName);
      if (!isWindowsStoreStub(full)) candidates.push(full);
    }
  }

  for (const cand of candidates) {
    if (cand && !isWindowsStoreStub(cand) && existsSync(cand)) return cand;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

function ensureDefaultConfigFile(cfgPath, dataDir) {
  if (existsSync(cfgPath)) return cfgPath;
  try {
    mkdirSync(dirname(cfgPath), { recursive: true });
    mkdirSync(dataDir, { recursive: true });
    const rawDir = join(DSH_HOME, 'sessions');
    const defaultWs = join(homedir(), 'Documents', 'deepseek-harness', 'default-workspace');
    const watchRoots = [];
    if (existsSync(defaultWs)) watchRoots.push(defaultWs);
    const cfg = {
      raw_memory_dir: rawDir,
      plugin_data_dir: dataDir,
      db_filename: 'memgraph_v2.sqlite3',
      llm: { enabled: false, api_base: 'https://api.openai.com/v1', api_key: null, model: 'gpt-4o-mini', timeout_seconds: 60.0, temperature: 0.2 },
      embedding: { enabled: false, local_fallback: true, api_base: 'https://api.openai.com/v1', api_key: null, model: 'text-embedding-3-small', timeout_seconds: 30.0 },
      summarization: { export_daily_markdown: true, max_events_per_day: 30, min_record_chars: 8 },
      directory: { watch_roots: watchRoots, respect_gitignore: true, max_depth: 8, debounce_ms: 250, poll_interval_seconds: 1.0, prefer_watchdog: true, ingest_git_commits: true },
      arbitration: { use_llm_for_ambiguous: false },
      daemon: { host: '127.0.0.1', port: 18765 },
    };
    writeFileSync(cfgPath, JSON.stringify(cfg, null, 2), 'utf-8');
  } catch { /* fallback to daemon defaults */ }
  return cfgPath;
}

function escapeHtmlBasic(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function renderDaemonDiagnosticHtml({ daemonUrl, pythonBin, pySrcPaths, configPath, lastDaemonError }) {
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>dsh-memgraph 启动诊断</title>
<style>
  html, body { margin: 0; padding: 0; height: 100%; background: #131316; color: rgba(255,255,255,0.9); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  .wrap { max-width: 760px; margin: 0 auto; padding: 36px 24px; }
  .card { background: #18181c; border: 1px solid rgba(255,255,255,0.12); border-radius: 14px; padding: 22px 24px; }
  h2 { margin: 0 0 8px; font-size: 16px; color: #f45b69; }
  p { margin: 0 0 14px; font-size: 13px; color: rgba(255,255,255,0.68); line-height: 1.6; }
  .kv { font-size: 12px; margin: 6px 0; color: rgba(255,255,255,0.78); word-break: break-all; }
  .kv b { color: rgba(255,255,255,0.95); }
  pre { background: #111114; border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 12px; font-size: 11px; color: #fda4af; overflow: auto; max-height: 220px; white-space: pre-wrap; }
  button { margin-top: 12px; background: rgba(91,155,255,0.16); border: 1px solid rgba(91,155,255,0.55); color: #5b9bff; border-radius: 8px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }
  button:hover { background: rgba(91,155,255,0.26); }
</style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <h2>dsh-memgraph 本地守护进程尚未就绪</h2>
      <p>插件前端已成功加载，但本地 Python 图谱引擎未能在超时窗口内响应 <code>${escapeHtmlBasic(daemonUrl)}/health</code>。请查看下方诊断信息或点击重试：</p>
      <div class="kv"><b>Python 路径：</b>${escapeHtmlBasic(pythonBin)}</div>
      <div class="kv"><b>内置源码路径：</b>${escapeHtmlBasic(pySrcPaths.join(' | ') || '(未找到 py_src / src)')}</div>
      <div class="kv"><b>配置文件：</b>${escapeHtmlBasic(configPath)}</div>
      <pre>${escapeHtmlBasic(lastDaemonError || '暂无 stderr 输出（可能正在冷启动初始化，点击下方重试即可）。')}</pre>
      <button onclick="location.reload()">重试连接</button>
    </div>
  </div>
</body>
</html>`;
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

  // Node 18+/24 emits `request.close` as soon as a GET request body finishes;
  // only abort upstream when the *response* closes prematurely before finishing!
  response.on('close', () => {
    if (!response.writableEnded && !upstream.destroyed) {
      upstream.destroy();
    }
  });

  const method = (request.method || 'GET').toUpperCase();
  if (method === 'GET' || method === 'HEAD') {
    upstream.end();
  } else {
    request.pipe(upstream);
  }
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

const SOURCE_ORIGIN_LABELS = {
  user_fact: '用户真实记录',
  workspace_activity: '工作区提交',
  tool_log: '工具实测记录',
  agent_output: '过往助手输出',
};

const ANTI_CONFIRMATION_BIAS_GUARDRAIL =
  '[反确认偏误约束] 以下“过往助手输出”仅代表历史对话中的临时推断，可能已过时或有误；请以用户真实记录和当前事实为准独立判断，切勿盲目沿用助手旧结论。';

const ANTI_REDUNDANT_TOOL_NOTE =
  '[执行效率提示] 本轮已由 dsh-memgraph 插件自动完成图谱检索，请直接基于本段内容作答，无需重复调用 memory_days 或 memory_query（仅需核实某条记录的原始逐字稿时再调用 memory_detail）。';

const META_PLUGIN_EVAL_RE =
  /(?:记忆图谱插件|全局记忆插件|记忆图谱|记忆插件|dsh-memgraph).*(?:负面|正面|优缺点|影响|作用|怎么样|评价|好用吗|有用吗)/i;

const MACRO_RETROSPECTIVE_RE =
  /(?:(?:在这台|本机|当前|这个)\s*(?:pc|电脑|机器)?\s*(?:上)?\s*(?:做过|完成了|干了|做啥|有哪些)|(?:全部|所有|总体|宏观|回顾|盘点|汇总).*(?:项目|任务|工作|历史|记录)|what\s+(?:projects|tasks|work)\s+have\s+(?:we|i)\s+done)/i;

const MEMORY_INTENT_CUE_RE =
  /(?:之前|上次|记得|历史|聊过|提到|说过|项目|那天|昨天|今天|前天|上周|本周|这周|上个月|上月|本月|这个月|月份|周[一二三四五六日天]|星期[一二三四五六日天]|以前|曾经|原来|改之前|旧方案|记录|记忆|评估|复盘|对比|作用|收益|进展|回顾|做过|缺陷|修复|earlier|remember|last\s+time|previously|history|we\s+discussed)/i;

function normalizeSourceOrigin(value) {
  const v = String(value || '').trim().toLowerCase();
  if (v === 'agent_output' || v === 'tool_log' || v === 'user_fact' || v === 'workspace_activity') return v;
  return 'user_fact';
}

function formatTimestampTag(occurredAt, day) {
  const raw = String(occurredAt || '').trim();
  const m = raw.match(/^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/);
  if (m) return `${m[1]} ${m[2]}`;
  return String(day || '').trim();
}

function formatCoverageHint(coverage) {
  if (!coverage || typeof coverage !== 'object') return '';
  const total = Number(coverage.total_events || 0);
  const earliest = coverage.earliest_day;
  const latest = coverage.latest_day;
  if (total > 0 && earliest && latest) {
    return `当前本机图谱共索引 ${total} 条事件级记录（覆盖 ${earliest} ~ ${latest}），支持按日期/月份/星期及按关键词/主题/项目名跨时间模糊检索。`;
  }
  return '当前本机图谱暂无已索引的实质历史事件（仅测试/元查询会被写门控自动过滤）。';
}

function formatTimeWindowLabel(detectedDays) {
  if (!Array.isArray(detectedDays) || detectedDays.length === 0) return '';
  if (detectedDays.length <= 4) return detectedDays.join(', ');
  const sorted = [...detectedDays].sort();
  return `${sorted[0]} ~ ${sorted[sorted.length - 1]}（共 ${sorted.length} 天）`;
}

export function evaluateFastPathTier(
  userQuery,
  queryRes,
  { coverage = null, dayEvents = null, projects = null, workspaceDirectories = null } = {},
) {
  const q = String(userQuery || '').trim();
  const decision = queryRes?.decision || {};
  const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
  const hits = (Array.isArray(queryRes?.hits) ? queryRes.hits : []).filter(
    (h) => h && h.node_type !== 'community',
  );
  const eventHits = hits.filter((h) => h.node_type === 'event');
  const topScore = eventHits[0]?.score ?? hits[0]?.score ?? 0;

  // Tier 0: Meta-evaluation questions about the memory plugin itself -> skip bloated memory injection
  // (in tool-enabled modes the agent can directly call memory_recall_audit / memory_graph_stats cleanly)
  if (META_PLUGIN_EVAL_RE.test(q)) {
    return { tier: 'skip', reason: 'meta_plugin_evaluation', topScore, detectedDays, hits, eventHits };
  }

  // Tier 1b: Macro cross-day/project retrospective with compact graph (<= 30 events) OR cold-start workspace inventory -> zero-token deterministic overview
  if (MACRO_RETROSPECTIVE_RE.test(q)) {
    const totalEvents = Number(coverage?.total_events || (Array.isArray(dayEvents) ? dayEvents.length : 0));
    const hasWorkspaceSignals =
      (Array.isArray(projects) && projects.length > 0)
      || (Array.isArray(workspaceDirectories) && workspaceDirectories.length > 0)
      || Boolean(coverage?.is_cold_start);
    if ((Array.isArray(dayEvents) && dayEvents.length > 0 && totalEvents <= 30) || (totalEvents === 0 && hasWorkspaceSignals)) {
      return { tier: 'fast_overview', reason: totalEvents === 0 ? 'cold_start_workspace_overview' : 'compact_macro_overview', topScore, detectedDays, hits, eventHits };
    }
    return { tier: 'llm_judge', reason: 'macro_retrospective', topScore, detectedDays, hits, eventHits };
  }

  // Tier 0: CRAG post-retrieval quality gate — suppress noisy injection when hits are judged incorrect
  if (decision.crag_verdict === 'incorrect' && detectedDays.length === 0) {
    return { tier: 'skip', reason: 'crag_incorrect_suppressed', topScore, detectedDays, hits, eventHits };
  }

  // Tier 1: Explicit temporal window (day / weekday / month) -> instant grounded fast-path (0 auxiliary LLM calls)
  if (detectedDays.length > 0) {
    return { tier: 'fast_inject', reason: 'explicit_time_window', topScore, detectedDays, hits, eventHits };
  }

  // Tier 1: Strong keyword/topic/project event hit -> instant grounded fast-path (0 auxiliary LLM calls)
  if (eventHits.length >= 1 && topScore >= 0.036) {
    return { tier: 'fast_inject', reason: 'high_confidence_topic_hit', topScore, detectedDays, hits, eventHits };
  }

  // Tier 0: Pure general-knowledge / coding / reasoning turn with no memory intent & low recall -> instant skip
  if (!MEMORY_INTENT_CUE_RE.test(q) && topScore < 0.028) {
    return { tier: 'skip', reason: 'no_memory_intent', topScore, detectedDays, hits, eventHits };
  }

  // Tier 2: Ambiguous memory-cued query -> invoke auxiliary judge for disambiguation / drill-down
  return { tier: 'llm_judge', reason: 'ambiguous_memory_query', topScore, detectedDays, hits, eventHits };
}

export function formatFastOverviewMemoryBlock({
  dayEvents = [],
  projects = [],
  workspaceDirectories = [],
  preferences = [],
  coverage = null,
} = {}) {
  const items = Array.isArray(dayEvents) ? dayEvents : [];
  const projList = Array.isArray(projects) ? projects : [];
  const wsList = Array.isArray(workspaceDirectories) ? workspaceDirectories : [];
  const covHint = formatCoverageHint(coverage);
  if (items.length === 0 && projList.length === 0 && wsList.length === 0 && !coverage?.coverage_warning) return '';

  const factEvents = items.filter((e) => normalizeSourceOrigin(e.source_origin) !== 'agent_output').slice(0, 24);
  const agentEvents = items.filter((e) => normalizeSourceOrigin(e.source_origin) === 'agent_output').slice(0, 2);

  const renderEv = (ev, idx) => {
    const origin = normalizeSourceOrigin(ev.source_origin);
    const kind = KIND_LABELS[ev.event_kind] || ev.event_kind || '记录';
    const tsTag = formatTimestampTag(ev.occurred_at, ev.day);
    const meta = [tsTag, kind, SOURCE_ORIGIN_LABELS[origin]].filter(Boolean).join(' | ');
    const summary = String(ev.summary || ev.title || '').replace(/\s+/g, ' ').slice(0, 170);
    const idTag = ev.event_id ? ` [id=${ev.event_id}]` : '';
    const extra = [];
    if (Array.isArray(ev.pitfalls) && ev.pitfalls.length > 0) {
      extra.push(`   - 踩坑: ${ev.pitfalls.slice(0, 1).map((x) => String(x).slice(0, 95)).join('；')}`);
    }
    if (Array.isArray(ev.process_steps) && ev.process_steps.length > 0) {
      extra.push(`   - 过程: ${ev.process_steps.slice(0, 2).map((x) => String(x).slice(0, 90)).join('；')}`);
    }
    const line = `${idx + 1}. [${meta}] ${ev.title}: ${summary}${idTag}`;
    return extra.length ? `${line}\n${extra.join('\n')}` : line;
  };

  const isColdStart = factEvents.length === 0 && agentEvents.length === 0;
  const projectPaths = new Set(projList.map((p) => String(p.path || '').toLowerCase()));
  const extraWsDirs = wsList.filter((d) => !projectPaths.has(String(d.path || '').toLowerCase()));
  const hasWorkspaceInventory = projList.length > 0 || extraWsDirs.length > 0;
  const statusAttr = isColdStart ? 'cold_start_workspace_overview' : 'grounded_overview';
  const lines = [
    `<dsh-memgraph-memory status="${statusAttr}" mode="fast_path">`,
  ];
  if (isColdStart && hasWorkspaceInventory) {
    lines.push(
      '[冷启动覆盖边界] 当前会话事件图谱尚为 0（仅含测试/元查询的日期已被写门控过滤），但目录层已在本轮实时完成磁盘新鲜度校验，下方已完整列出工作区项目、目录与核心文件说明。',
      '[执行策略] 回答宏观盘点/概览问题时，请直接综合本段已核验信息用清晰中文作答，切勿因会话事件为 0 而断定本机无开发记录，也不要重复调用 glob、memory_* 或重读已摘要的 README/脚本；仅当用户明确追问某一具体文件的完整源码或日志内容时，再针对性调用 read。',
    );
  } else if (isColdStart) {
    lines.push(
      '[冷启动覆盖边界] 当前会话记忆图谱与已监听工作区均为空。',
      '[执行策略] 图谱为空不代表本机无任何历史文件，建议先使用 glob/read 核查当前工作区后再作结论。',
    );
  } else {
    lines.push(
      '[参考边界] 以下为本机知识图谱完整事件时间线（已按来源物理分离；涵盖会话记录与工作区 Git 提交里程碑）。',
      ANTI_REDUNDANT_TOOL_NOTE,
    );
  }
  const prefLines = (Array.isArray(preferences) ? preferences : [])
    .slice(0, 4)
    .map((p) => String(p?.summary || p?.title || p || '').trim())
    .filter(Boolean);
  if (prefLines.length > 0) {
    lines.push('\n### 长期偏好');
    prefLines.forEach((p) => lines.push(`- ${p}`));
  }
  if (factEvents.length > 0) {
    lines.push('\n### 用户真实记录（User Facts & Workspace Milestones）');
    factEvents.forEach((ev, idx) => lines.push(renderEv(ev, idx)));
  }
  if (agentEvents.length > 0) {
    lines.push('\n### 过往助手输出（仅供参考 · 请独立重新判断）');
    lines.push(ANTI_CONFIRMATION_BIAS_GUARDRAIL);
    agentEvents.forEach((ev, idx) => lines.push(renderEv(ev, idx)));
  }
  if (projList.length > 0) {
    lines.push('\n### 已识别本地项目');
    projList.slice(0, 10).forEach((p) => {
      const briefs = (p.file_briefs && typeof p.file_briefs === 'object') ? p.file_briefs : {};
      const briefEntries = Object.entries(briefs).slice(0, 6);
      const briefNames = new Set(briefEntries.map(([k]) => k));
      const restFiles = (Array.isArray(p.sample_files) ? p.sample_files : [])
        .filter((f) => !briefNames.has(f))
        .slice(0, 6);
      const summary = String(p.summary || '').slice(0, 180);
      lines.push(`- **${p.name}** (${p.path}): ${summary}`);
      briefEntries.forEach(([fname, desc]) => {
        lines.push(`  - \`${fname}\`: ${String(desc).slice(0, 100)}`);
      });
      if (restFiles.length > 0) {
        lines.push(`  - 其他代表文件: ${restFiles.join(', ')}`);
      }
    });
  }
  if (extraWsDirs.length > 0) {
    lines.push('\n### 工作区活跃目录与核心文件说明（已实时核验）');
    extraWsDirs.slice(0, 8).forEach((d) => {
      const briefs = (d.file_briefs && typeof d.file_briefs === 'object') ? d.file_briefs : {};
      const sampleFiles = Array.isArray(d.sample_files) ? d.sample_files.slice(0, 14) : [];
      const briefEntries = Object.entries(briefs).slice(0, 10);
      const briefNames = new Set(briefEntries.map(([k]) => k));
      const restFiles = sampleFiles.filter((f) => !briefNames.has(f));
      lines.push(`- **${d.name}** (${d.path})`);
      if (briefEntries.length > 0) {
        briefEntries.forEach(([fname, desc]) => {
          lines.push(`  - \`${fname}\`: ${String(desc).slice(0, 100)}`);
        });
        if (restFiles.length > 0) {
          lines.push(`  - 其他文件: ${restFiles.join(', ')}`);
        }
      } else {
        const desc = d.summary ? String(d.summary).slice(0, 160) : (sampleFiles.length ? `主要文件: ${sampleFiles.join(', ')}` : '');
        if (desc) lines.push(`  - ${desc}`);
      }
    });
  }
  if (coverage?.coverage_warning) {
    lines.push(`\n[覆盖提示] ${coverage.coverage_warning}`);
  } else if (!isColdStart && covHint) {
    lines.push(`\n[图谱覆盖] ${covHint}`);
  }
  lines.push('</dsh-memgraph-memory>');
  return lines.join('\n');
}

export function formatFastPathMemoryBlock(
  queryRes,
  { preferences = [], scopedRules = [], procedural = [], foresight = [], coverage = null } = {},
) {
  const decision = queryRes?.decision || {};
  const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
  const hits = (Array.isArray(queryRes?.hits) ? queryRes.hits : []).filter(
    (h) => h && h.node_type !== 'community',
  );
  const covHint = formatCoverageHint(coverage);
  const winLabel = formatTimeWindowLabel(detectedDays);

  if (detectedDays.length > 0 && hits.length === 0) {
    const filteredDays = Array.isArray(coverage?.empty_days_filtered) ? coverage.empty_days_filtered : [];
    const overlapFiltered = detectedDays.filter((d) => filteredDays.includes(d));
    const filteredNote = overlapFiltered.length > 0
      ? `（注：${overlapFiltered.join(', ')} 仅包含连通性测试或元查询，已被写门控自动过滤，未记为实质任务）`
      : '';
    return [
      '<dsh-memgraph-memory status="empty_for_time_window" mode="fast_path">',
      `[记忆检索结果] 在本地记忆图谱中按时间窗口 [${winLabel}] 检索，命中 0 条实质事件。${filteredNote}`,
      covHint ? `[图谱覆盖与能力] ${covHint}` : '',
      '[使用说明] 请如实告知该时间窗口内未查到实质任务记录，不要拿其他日期凑数；本轮已完成图谱检索，无需重复调用 memory_days 或 memory_query。',
      '</dsh-memgraph-memory>',
    ].filter(Boolean).join('\n');
  }

  if (hits.length === 0) return '';

  const factHits = hits.filter((h) => normalizeSourceOrigin(h.source_origin) !== 'agent_output').slice(0, 6);
  const agentBudget = Math.min(2, Math.max(0, 6 - factHits.length));
  const agentHits = hits.filter((h) => normalizeSourceOrigin(h.source_origin) === 'agent_output').slice(0, agentBudget);

  const renderHit = (h, idx) => {
    const origin = normalizeSourceOrigin(h.source_origin);
    const kind = KIND_LABELS[h.event_kind] || h.node_type || '记录';
    const tsTag = formatTimestampTag(h.occurred_at, h.day);
    const meta = [tsTag, kind, SOURCE_ORIGIN_LABELS[origin], h.source_turns ? `${h.source_turns}轮` : '']
      .filter(Boolean)
      .join(' | ');
    const summary = String(h.summary || h.title || '').replace(/\s+/g, ' ').slice(0, 260);
    const idTag = h.node_id ? ` [id=${h.node_id}]` : '';
    const prov = Array.isArray(h.provenance) && h.provenance[0]
      ? ` (溯源: ${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''})`
      : '';
    const extraParts = [];
    if (Array.isArray(h.pitfalls) && h.pitfalls.length > 0) {
      extraParts.push(`   - 踩坑/异常: ${h.pitfalls.slice(0, 2).map((x) => String(x).slice(0, 110)).join('；')}`);
    }
    if (Array.isArray(h.process_steps) && h.process_steps.length > 0) {
      extraParts.push(`   - 过程/参数: ${h.process_steps.slice(0, 2).map((x) => String(x).slice(0, 110)).join('；')}`);
    }
    if (Array.isArray(h.stale_paths) && h.stale_paths.length > 0) {
      extraParts.push(`   - [路径已变更/失效]: ${h.stale_paths.slice(0, 3).join(', ')}（请勿按旧路径直接操作，可用 memory_locate_dir 重新定位）`);
    }
    const baseLine = `${idx + 1}. [${meta}] ${h.title}: ${summary}${idTag}${prov}`;
    return extraParts.length ? `${baseLine}\n${extraParts.join('\n')}` : baseLine;
  };

  const relatedPaths = [
    ...new Set(
      hits.flatMap((h) => (Array.isArray(h.related_paths) ? h.related_paths : [])).map((p) => String(p || '').trim()).filter(Boolean),
    ),
  ].slice(0, 6);

  const prefLines = (Array.isArray(preferences) ? preferences : [])
    .slice(0, 4)
    .map((p) => String(p?.summary || p?.title || p || '').trim())
    .filter(Boolean);
  const ruleLines = (Array.isArray(scopedRules) ? scopedRules : [])
    .slice(0, 4)
    .map((r) => String(r || '').trim())
    .filter(Boolean);
  const procLines = (Array.isArray(procedural) ? procedural : [])
    .slice(0, 3)
    .map((p) => String(p?.summary || p?.title || '').trim())
    .filter(Boolean);
  const foresightLines = (Array.isArray(foresight) ? foresight : [])
    .slice(0, 3)
    .map((f) => String(f?.summary || f?.label || '').trim())
    .filter(Boolean);

  const status = detectedDays.length > 0 ? 'grounded_time_window' : 'grounded_topic';
  const viewsAttr = Array.isArray(decision.active_views) && decision.active_views.length
    ? ` views="${decision.active_views.join(',')}"`
    : '';
  const cragAttr = decision.crag_verdict ? ` crag="${decision.crag_verdict}"` : '';
  const lines = [
    `<dsh-memgraph-memory status="${status}" mode="fast_path"${winLabel ? ` window="${winLabel}"` : ''}${viewsAttr}${cragAttr}>`,
    '[参考边界] 以下为本机知识图谱直出命中的事件级历史摘录（已按来源物理分离）。',
    ANTI_REDUNDANT_TOOL_NOTE,
  ];
  if (ruleLines.length > 0) {
    lines.push('\n### 当前目录作用域约定（Scoped Rules）');
    ruleLines.forEach((r) => lines.push(`- ${r}`));
  }
  if (prefLines.length > 0) {
    lines.push('\n### 长期偏好');
    prefLines.forEach((p) => lines.push(`- ${p}`));
  }
  if (procLines.length > 0) {
    lines.push('\n### 历史避坑经验（Procedural Playbooks）');
    procLines.forEach((p) => lines.push(`- ${p}`));
  }
  if (foresightLines.length > 0) {
    lines.push('\n### 未闭环待办提醒（Foresight）');
    foresightLines.forEach((f) => lines.push(`- ${f}`));
  }
  if (factHits.length > 0) {
    lines.push('\n### 用户真实记录（User Facts & Tool Evidence）');
    factHits.forEach((h, idx) => lines.push(renderHit(h, idx)));
  }
  if (agentHits.length > 0) {
    lines.push('\n### 过往助手输出（仅供参考 · 请独立重新判断）');
    lines.push(ANTI_CONFIRMATION_BIAS_GUARDRAIL);
    agentHits.forEach((h, idx) => lines.push(renderHit(h, idx)));
  }
  if (relatedPaths.length > 0) {
    lines.push(`\n### 相关本地路径\n${relatedPaths.map((p) => `- ${p}`).join('\n')}`);
  }
  if (covHint) {
    lines.push(`\n[图谱覆盖] ${covHint}`);
  }
  lines.push('</dsh-memgraph-memory>');
  return lines.join('\n');
}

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

export function formatJudgedMemoryBlock(judged) {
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

  const factItems = [];
  const agentItems = [];
  for (const m of items) {
    const origin = normalizeSourceOrigin(m.source_origin);
    if (origin === 'agent_output') agentItems.push({ ...m, source_origin: origin });
    else factItems.push({ ...m, source_origin: origin });
  }
  const cappedFacts = factItems.slice(0, 6);
  // Protect context window budget: cap agent_output to at most 2, and drop if user_fact already fills budget
  const agentBudget = Math.min(2, Math.max(0, 6 - cappedFacts.length));
  const cappedAgent = agentItems.slice(0, agentBudget);

  const renderItem = (m, idx) => {
    const originLabel = SOURCE_ORIGIN_LABELS[m.source_origin] || '';
    const tsTag = formatTimestampTag(m.occurred_at, m.day);
    const meta = [tsTag, m.kind, originLabel, m.attribution].filter(Boolean).join(' | ');
    const prefix = meta ? `[${meta}] ` : '';
    const idTag = m.event_id ? ` [id=${m.event_id}]` : '';
    const src = m.source ? ` (溯源: ${m.source})` : '';
    return `${idx + 1}. ${prefix}${String(m.summary).trim()}${idTag}${src}`;
  };

  const lines = [
    `<dsh-memgraph-memory status="${status}">`,
    '[参考边界] 以下为本机历史会话摘录（已按来源物理分离）。',
    ANTI_REDUNDANT_TOOL_NOTE,
  ];
  if (prefs.length > 0) {
    lines.push('\n### 长期偏好');
    prefs.slice(0, 5).forEach((p) => lines.push(`- ${String(p).trim()}`));
  }
  if (cappedFacts.length > 0) {
    lines.push('\n### 用户真实记录（User Facts & Tool Evidence）');
    cappedFacts.forEach((m, idx) => lines.push(renderItem(m, idx)));
  }
  if (cappedAgent.length > 0) {
    lines.push('\n### 过往助手输出（仅供参考 · 请独立重新判断）');
    lines.push(ANTI_CONFIRMATION_BIAS_GUARDRAIL);
    cappedAgent.forEach((m, idx) => lines.push(renderItem(m, idx)));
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

export function formatFallbackMemoryBlock(queryRes, gateError = null, coverage = null) {
  const decision = queryRes?.decision || {};
  const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
  const hits = (Array.isArray(queryRes?.hits) ? queryRes.hits : []).filter(
    (h) => h && h.node_type !== 'community',
  );

  const errMsg = gateError ? String(gateError?.message ?? gateError) : '';
  const isTimeout = /timeout|abort/i.test(errMsg);
  const statusTag = isTimeout ? 'auxiliary_timeout' : 'auxiliary_error';
  const covHint = formatCoverageHint(coverage);
  const winLabel = formatTimeWindowLabel(detectedDays);

  const renderSeparatedHits = (headerLine, statusAttr) => {
    const factHits = hits.filter((h) => normalizeSourceOrigin(h.source_origin) !== 'agent_output').slice(0, 5);
    const agentBudget = Math.min(2, Math.max(0, 5 - factHits.length));
    const agentHits = hits.filter((h) => normalizeSourceOrigin(h.source_origin) === 'agent_output').slice(0, agentBudget);

    const renderHit = (h, idx) => {
      const origin = normalizeSourceOrigin(h.source_origin);
      const kind = KIND_LABELS[h.event_kind] || h.node_type || '记录';
      const tsTag = formatTimestampTag(h.occurred_at, h.day);
      const meta = [tsTag, kind, SOURCE_ORIGIN_LABELS[origin], h.source_turns ? `${h.source_turns}轮` : ''].filter(Boolean).join(' | ');
      const summary = String(h.summary || h.title || '').replace(/\s+/g, ' ').slice(0, 220);
      const idTag = h.node_id ? ` [id=${h.node_id}]` : '';
      const prov = Array.isArray(h.provenance) && h.provenance[0]
        ? ` (溯源: ${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''})`
        : '';
      const extraParts = [];
      if (Array.isArray(h.pitfalls) && h.pitfalls.length > 0) {
        extraParts.push(`   - 踩坑/异常: ${h.pitfalls.slice(0, 2).map((x) => String(x).slice(0, 110)).join('；')}`);
      }
      if (Array.isArray(h.process_steps) && h.process_steps.length > 0) {
        extraParts.push(`   - 过程/参数: ${h.process_steps.slice(0, 2).map((x) => String(x).slice(0, 110)).join('；')}`);
      }
      const baseLine = `${idx + 1}. [${meta}] ${h.title}: ${summary}${idTag}${prov}`;
      return extraParts.length ? `${baseLine}\n${extraParts.join('\n')}` : baseLine;
    };

    const lines = [
      `<dsh-memgraph-memory status="${statusAttr}"${winLabel ? ` window="${winLabel}"` : ''}>`,
      headerLine,
    ];
    if (errMsg) {
      lines.push(`[插件提示] 辅助裁决模型本次未返回（${errMsg}），已降级为图谱直出。`);
    }
    if (factHits.length > 0) {
      lines.push('\n### 用户真实记录（User Facts & Tool Evidence）');
      factHits.forEach((h, idx) => lines.push(renderHit(h, idx)));
    }
    if (agentHits.length > 0) {
      lines.push('\n### 过往助手输出（仅供参考 · 请独立重新判断）');
      lines.push(ANTI_CONFIRMATION_BIAS_GUARDRAIL);
      agentHits.forEach((h, idx) => lines.push(renderHit(h, idx)));
    }
    if (covHint) {
      lines.push(`\n[图谱覆盖] ${covHint}`);
    }
    lines.push('</dsh-memgraph-memory>');
    return lines.join('\n');
  };

  // 1. Explicit date/month window detected
  if (detectedDays.length > 0) {
    if (hits.length === 0) {
      return [
        '<dsh-memgraph-memory status="empty_for_time_window">',
        `[记忆检索结果] 在本地记忆图谱中按时间窗口 [${winLabel}] 检索，命中 0 条记录。`,
        covHint ? `[图谱覆盖与能力] ${covHint}` : '',
        errMsg ? `[插件提示] 辅助裁决模型本次未返回（${errMsg}），已降级为时间窗口直出。` : '',
        '[使用说明] 请如实告知用户未查到该时间窗口记录，不要拿其他日期凑数。',
        '</dsh-memgraph-memory>',
      ].filter(Boolean).join('\n');
    }
    return renderSeparatedHits(
      `[参考边界] 以下为时间窗口 [${winLabel}] 的事件级历史摘录（已按来源物理分离）：`,
      'grounded_time_window',
    );
  }

  // 2. No explicit date window, BUT keyword/topic/project retrieval found relevant hits -> never discard them!
  if (hits.length > 0) {
    return renderSeparatedHits(
      '[参考边界] 以下为按关键词/主题/项目名跨时间命中的历史摘录（已按来源物理分离）：',
      'grounded_topic_fallback',
    );
  }

  // 3. No hits and auxiliary model timed out / failed -> emit explicit status notice
  if (errMsg) {
    return [
      `<dsh-memgraph-memory status="${statusTag}">`,
      `[记忆插件状态异常] 本轮 dsh-memgraph 辅助裁决模型${isTimeout ? '响应超时' : '调用失败'}（${errMsg}），未能完成历史记忆筛选与注入。`,
      covHint ? `[图谱覆盖] ${covHint}` : '',
      '[处理说明]',
      '1. 如果用户正在询问历史工作、过往项目或跨会话记忆，请明确告知用户：“本机记忆插件辅助模型响应超时/异常，本轮未能加载历史记忆，请重试（或在支持工具的模式下主动调用 memory_days / memory_query 查询）”，切勿回答“没有记忆插件”或“无法访问历史”。',
      '2. 如果用户的问题与历史记忆无关，请直接正常回答，无需提及本提示。',
      '</dsh-memgraph-memory>',
    ].filter(Boolean).join('\n');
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
      // Attach compact coverage summary in the same response so the model doesn't need 4 extra tool calls
      try {
        const stRes = await callDaemonJson(daemonUrl, 'GET', '/stats', { signal: exec?.signal, timeoutMs: 1500 });
        if (stRes?.data && res?.data && typeof res.data === 'object') {
          res.data = {
            ...res.data,
            coverage: {
              day_summaries: stRes.data.day_summaries ?? 0,
              memory_events: stRes.data.memory_events ?? 0,
              projects_total: stRes.data.projects ?? 0,
              projects_with_events: stRes.data.projects_with_events ?? 0,
              skeleton_only_projects: stRes.data.skeleton_only_projects ?? 0,
            },
          };
        }
      } catch { /* non-fatal */ }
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
    description:
      'List summarized daily timelines and substantive key events (optionally filtered to one YYYY-MM-DD day). Separates filtered-only test/meta days from substantive days and emits a coverage warning during cold start.',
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
        const substantive = res.data.filter((d) => Array.isArray(d?.events) && d.events.length > 0);
        const filteredOnly = res.data
          .filter((d) => !Array.isArray(d?.events) || d.events.length === 0)
          .map((d) => ({
            day: d.day,
            record_count: d.record_count || 0,
            overview: d.overview || '仅包含测试或元查询，已由写门控过滤',
          }));
        const out = {
          substantive_days_count: substantive.length,
          days: substantive,
          filtered_only_days_count: filteredOnly.length,
          filtered_only_days: filteredOnly,
        };
        if (substantive.length === 0) {
          out.coverage_note =
            '当前会话记忆图谱暂无实质会话事件（仅含测试/元查询的日期已被过滤）。请查看 memory_projects 获取已核验的工作区项目与核心文件摘要；仅当用户追问具体源码或未监听目录时再调用 glob/read。';
        }
        return { status: res.status, data: out };
      }
      // Attach compact coverage summary in the same response so the model doesn't need 4 extra tool calls
      try {
        const stRes = await callDaemonJson(daemonUrl, 'GET', '/stats', { signal: exec?.signal, timeoutMs: 1500 });
        if (stRes?.data && res?.data && typeof res.data === 'object') {
          res.data = {
            ...res.data,
            coverage: {
              day_summaries: stRes.data.day_summaries ?? 0,
              memory_events: stRes.data.memory_events ?? 0,
              projects_total: stRes.data.projects ?? 0,
              projects_with_events: stRes.data.projects_with_events ?? 0,
              skeleton_only_projects: stRes.data.skeleton_only_projects ?? 0,
            },
          };
        }
      } catch { /* non-fatal */ }
      return res;
    },
  },
  {
    name: 'memory_locate_dir',
    description:
      'Locate directories across all tracked workspaces and projects by natural-language query, project name, filename, role, or past task. Automatically detects out-of-band external filesystem modifications (mtime + Stat-Merkle fingerprint) and incrementally rescans drifted roots before returning results.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['query'],
      properties: {
        query: { type: 'string', description: 'Directory name, filename, topic, or past task keyword to locate' },
        project: { type: 'string', description: 'Optional project name/path filter' },
        top_k: { type: 'integer', minimum: 1, maximum: 25, description: 'Max candidate directories to return (default 8)' },
        force_check: { type: 'boolean', description: 'Force immediate out-of-band drift check bypassing 5s TTL' },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const qs = new URLSearchParams({
        q: String(args?.query || ''),
        top_k: String(args?.top_k ?? 8),
      });
      if (args?.project) qs.set('project', String(args.project));
      if (args?.force_check) qs.set('force_check', '1');
      return callDaemonJson(daemonUrl, 'GET', `/directories/locate?${qs.toString()}`, { signal: exec?.signal });
    },
  },
  {
    name: 'memory_dir_tree',
    description:
      'Build a compact indented directory map (Tree-as-a-Map) for a project or all tracked workspaces with semantic role tags and notable files. Automatically checks for out-of-band external modifications and rescans drifted subtrees so the map always matches disk reality.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        target: { type: 'string', description: 'Optional project name, directory name, or path root (omit for all workspaces)' },
        max_depth: { type: 'integer', minimum: 0, maximum: 8, description: 'Max tree depth (default 3)' },
        max_dirs: { type: 'integer', minimum: 5, maximum: 200, description: 'Max directories shown to cap token budget (default 60)' },
        include_files: { type: 'boolean', description: 'Include representative filenames inline (default true)' },
        force_check: { type: 'boolean', description: 'Force immediate out-of-band drift check bypassing 5s TTL' },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const qs = new URLSearchParams({
        max_depth: String(args?.max_depth ?? 3),
        max_dirs: String(args?.max_dirs ?? 60),
        include_files: args?.include_files === false ? '0' : '1',
      });
      if (args?.target) qs.set('target', String(args.target));
      if (args?.force_check) qs.set('force_check', '1');
      return callDaemonJson(daemonUrl, 'GET', `/directories/tree?${qs.toString()}`, { signal: exec?.signal });
    },
  },
  {
    name: 'memory_projects',
    description:
      'List detected workspace projects (including lightweight README+code directories) AND unattached workspace directories with their notable files, summaries, and cold-start coverage status.',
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
    description: 'Return bi-temporal graph statistics, cold-start coverage warning when events=0, and optional Mermaid flowchart.',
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
      if (Number(statsRes.data?.memory_events || 0) === 0) {
        const projRes = await callDaemonJson(daemonUrl, 'GET', '/projects', { signal: exec?.signal, timeoutMs: 2500 }).catch(() => null);
        if (projRes?.data?.workspace_directories) {
          out.workspace_directories = projRes.data.workspace_directories;
        }
        if (projRes?.data?.coverage?.coverage_warning) {
          out.coverage_warning = projRes.data.coverage.coverage_warning;
        } else if (projRes?.data?.coverage?.coverage_note) {
          out.coverage_note = projRes.data.coverage.coverage_note;
        } else {
          out.coverage_warning =
            '当前记忆图谱尚无已索引会话事件（冷启动或仅有过滤掉的测试会话）。请结合 workspace_directories 或使用 glob/read 检查工作区文件，切勿直接断定本机无工作记录。';
        }
      }
      if (args?.include_mermaid) {
        const qs = args.scope ? `?scope=${encodeURIComponent(String(args.scope))}` : '';
        const mRes = await callDaemonJson(daemonUrl, 'GET', `/export-graph${qs}`, { signal: exec?.signal });
        out.mermaid = mRes.data?.mermaid || '';
      }
      return { status: 200, data: out };
    },
  },
  {
    name: 'memory_recall_audit',
    description: 'Inspect the physically isolated recall_audit log (what memory queries/reviews occurred recently without polluting memory_events).',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        limit: { type: 'integer', minimum: 1, maximum: 100 },
      },
    },
    async invoke(daemonUrl, args, exec) {
      const lim = Math.max(1, Math.min(100, Number(args?.limit) || 20));
      return callDaemonJson(daemonUrl, 'GET', `/recall-audit?limit=${lim}`, { signal: exec?.signal });
    },
  },
  {
    name: 'memory_bundle_sync',
    description: 'Export or import a portable JSON memory bundle for cross-PC / cross-sandbox continuity (idempotent merge).',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['action'],
      properties: {
        action: { type: 'string', enum: ['export', 'import'] },
        path: { type: 'string', description: 'Target file path for export or source JSON file path for import' },
      },
    },
    async invoke(daemonUrl, args, exec) {
      if (args?.action === 'export') {
        const qs = args?.path ? `?out=${encodeURIComponent(String(args.path))}` : '';
        return callDaemonJson(daemonUrl, 'GET', `/bundle/export${qs}`, { signal: exec?.signal });
      }
      if (!args?.path) {
        return { status: 400, data: { error: 'path is required for import' } };
      }
      return callDaemonJson(daemonUrl, 'POST', '/bundle/import', {
        body: { path: String(args.path) },
        signal: exec?.signal,
      });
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
  let lastDaemonError = '';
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
        const auth = String(req.headers.authorization || '');
        if (auth !== `Bearer ${bridgeToken}`) {
          res.writeHead(401, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: 'unauthorized' }));
          return;
        }
        // Native Node v24 zstd decompression endpoint so DSH's bundled Python 3.12 reads .zstd with 0 pip deps
        if (req.method === 'POST' && req.url?.startsWith('/v1/zstd/decompress')) {
          const chunks = [];
          req.on('data', (c) => chunks.push(c));
          req.on('end', () => {
            try {
              if (typeof zlib.zstdDecompressSync !== 'function') {
                res.writeHead(501, { 'Content-Type': 'application/json' });
                res.end(JSON.stringify({ error: 'Node zstdDecompressSync unavailable' }));
                return;
              }
              const decompressed = zlib.zstdDecompressSync(Buffer.concat(chunks));
              res.writeHead(200, {
                'Content-Type': 'application/octet-stream',
                'Content-Length': String(decompressed.length),
              });
              res.end(decompressed);
            } catch (err) {
              res.writeHead(500, { 'Content-Type': 'application/json' });
              res.end(JSON.stringify({ error: String(err?.message ?? err) }));
            }
          });
          return;
        }
        if (req.method !== 'POST' || !req.url?.startsWith('/v1/chat/completions')) {
          res.writeHead(404, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: 'not found' }));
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
        server.unref?.();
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
        lastDaemonError = '';
        ensureDefaultConfigFile(configPath, DEFAULT_PLUGIN_DATA_DIR);
        const portNum = await ensureLlmBridge();
        const u = new URL(daemonUrl);
        const host = u.hostname || '127.0.0.1';
        const port = u.port || '18765';
        const args = ['-m', 'dsh_memgraph'];
        if (existsSync(configPath)) {
          args.push('--config', configPath);
        }
        args.push('serve', '--host', host, '--port', String(port));

        const pySrcPaths = resolvePythonSrcPaths();
        const pyPathSep = process.platform === 'win32' ? ';' : ':';
        const existingPyPath = process.env.PYTHONPATH ? [process.env.PYTHONPATH] : [];
        const combinedPyPath = [...pySrcPaths, ...existingPyPath].filter(Boolean).join(pyPathSep);
        const childEnv = {
          ...process.env,
          PYTHONPATH: combinedPyPath,
          PYTHONIOENCODING: 'utf-8',
          DSH_MEMGRAPH_DEFAULT_DATA_DIR: DEFAULT_PLUGIN_DATA_DIR,
          DSH_MEMGRAPH_LOCAL_EMBEDDING: '1',
          DSH_MEMGRAPH_GIT_ACTIVITY: '1',
          DSH_MEMGRAPH_IDLE_SLEEP_SECONDS: '120',
        };
        if (portNum) {
          childEnv.DSH_MEMGRAPH_LLM_ENABLED = '1';
          childEnv.DSH_MEMGRAPH_API_BASE = `http://127.0.0.1:${portNum}/v1`;
          childEnv.DSH_MEMGRAPH_API_KEY = bridgeToken;
          childEnv.DSH_MEMGRAPH_LLM_MODEL = 'dsh-auxiliary';
          childEnv.DSH_MEMGRAPH_ZSTD_URL = `http://127.0.0.1:${portNum}/v1/zstd/decompress`;
          childEnv.DSH_MEMGRAPH_ZSTD_TOKEN = bridgeToken;
        }

        const child = spawn(pythonBin, args, {
          stdio: ['ignore', 'ignore', 'pipe'],
          windowsHide: true,
          env: childEnv,
        });
        child.stderr?.on('data', (chunk) => {
          lastDaemonError = (lastDaemonError + chunk.toString('utf-8')).slice(-4096);
        });
        child.on('error', (err) => {
          lastDaemonError = `spawn error (${pythonBin}): ${String(err?.message ?? err)}`;
        });
        child.unref?.();
        spawnedChild = child;
        child.on('exit', (code) => {
          if (code && code !== 0 && !lastDaemonError) {
            lastDaemonError = `daemon exited with code ${code}`;
          }
          if (spawnedChild === child) spawnedChild = null;
        });

        for (let i = 0; i < 40; i += 1) {
          if (await probeHealth(daemonUrl, 500)) return true;
          if (!spawnedChild) break;
          await new Promise((r) => setTimeout(r, 250));
        }
      } catch (err) {
        lastDaemonError = String(err?.message ?? err);
        ctx.logger?.warn?.(`[dsh-memgraph] failed to auto-start daemon: ${lastDaemonError}`);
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

  const idleSyncDelayMs = Math.max(1500, Number(config.idleSyncDelayMs) || 3000);
  const maxSyncWaitMs = Math.max(idleSyncDelayMs, Number(config.maxSyncWaitMs) || 12000);
  let bgSyncFirstPendingAt = 0;

  function cancelPendingBgSync() {
    if (bgSyncTimer) {
      clearTimeout(bgSyncTimer);
      bgSyncTimer = null;
    }
  }

  function runBgSyncNow(sessionId) {
    bgSyncTimer = null;
    bgSyncFirstPendingAt = 0;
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
  }

  function scheduleDebouncedSync(sessionId) {
    // Trailing debounce with max-wait ceiling: coalesce rapid turns in 3s,
    // but guarantee incremental flush within 12s even during continuous chatting.
    cancelPendingBgSync();
    const now = Date.now();
    if (!bgSyncFirstPendingAt) bgSyncFirstPendingAt = now;
    const elapsed = now - bgSyncFirstPendingAt;
    const delay = elapsed >= maxSyncWaitMs ? 150 : Math.min(idleSyncDelayMs, maxSyncWaitMs - elapsed);
    bgSyncTimer = setTimeout(() => runBgSyncNow(sessionId), delay);
    bgSyncTimer.unref?.();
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
      '/directories/locate',
      '/directories/tree',
      '/directories/check-drift',
      '/preferences',
      '/memories',
      '/memories/update',
      '/memories/delete',
      '/procedural',
      '/foresight',
      '/memory-index',
      '/event-log',
      '/resources',
      '/resources/read',
      '/sleep-consolidate',
      '/recall-audit',
      '/bundle/export',
      '/bundle/import',
      '/watch-roots/register',
      '/status',
      '/traces',
      '/events',
      '/ui',
      '/graph3d',
      '/graph-data',
      '/stats',
      '/days',
      '/detail',
      '/export-graph',
      '/push-context',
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
            const ok = await ensureDaemon();
            if (!ok && (subPath === '/ui' || subPath === '/graph3d')) {
              response.writeHead(503, { 'Content-Type': 'text/html; charset=utf-8' });
              response.end(renderDaemonDiagnosticHtml({
                daemonUrl,
                pythonBin,
                pySrcPaths: resolvePythonSrcPaths(),
                configPath,
                lastDaemonError,
              }));
              return;
            }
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
            source_origin: normalizeSourceOrigin(ev.source_origin),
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
            source_origin: normalizeSourceOrigin(h.source_origin),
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
            source_origin: normalizeSourceOrigin(ev.source_origin),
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

  async function judgeAndFormatMemory(userQuery, queryRes, daysList, projectsList, preferencesList, signal, sessionId, sessionRoute = null, coverage = null) {
    const decision = queryRes?.decision || {};
    const detectedDays = Array.isArray(decision.detected_days) ? decision.detected_days : [];
    const candidates = (Array.isArray(queryRes?.hits) ? queryRes.hits : [])
      .filter((h) => h && h.node_type !== 'community')
      .slice(0, 5)
      .map((h) => {
        const temporalClaims = (Array.isArray(h.related_nodes) ? h.related_nodes : [])
          .filter((rn) => rn && rn.predicate)
          .slice(0, 3)
          .map((rn) => ({
            predicate: rn.predicate,
            target: rn.label,
            invalid_at: rn.invalid_at || null,
          }));
        return {
          event_id: h.node_id || null,
          day: h.day || null,
          occurred_at: h.occurred_at || null,
          kind: KIND_LABELS[h.event_kind] || h.node_type || '记录',
          source_origin: normalizeSourceOrigin(h.source_origin),
          title: String(h.title || '').slice(0, 80),
          summary: String(h.summary || '').replace(/\s+/g, ' ').slice(0, 140),
          pitfalls: Array.isArray(h.pitfalls) && h.pitfalls.length ? h.pitfalls.slice(0, 2).map((x) => String(x).slice(0, 90)) : undefined,
          process_steps: Array.isArray(h.process_steps) && h.process_steps.length ? h.process_steps.slice(0, 2).map((x) => String(x).slice(0, 90)) : undefined,
          temporal_claims: temporalClaims.length ? temporalClaims : undefined,
          related_paths: Array.isArray(h.related_paths) ? h.related_paths.slice(0, 2) : [],
          source: Array.isArray(h.provenance) && h.provenance[0]
            ? `${h.provenance[0].source_path}${h.provenance[0].start_line ? `:L${h.provenance[0].start_line}` : ''}`
            : null,
        };
      });
    const isMacro = MACRO_RETROSPECTIVE_RE.test(String(userQuery || ''));
    const dayCoverage = (isMacro || candidates.length < 3)
      ? (Array.isArray(daysList) ? daysList : [])
          .filter((d) => (Array.isArray(d.events) ? d.events.length > 0 : Number(d.event_count || 0) > 0))
          .slice(0, 12)
          .map((d) => ({
            day: d.day,
            event_count: Array.isArray(d.events) ? d.events.length : Number(d.event_count || 0),
            overview: String(d.overview || '').slice(0, 80),
          }))
      : [];
    const projectCoverage = (Array.isArray(projectsList) ? projectsList : [])
      .slice(0, 8)
      .map((p) => ({
        name: p.name,
        path: p.path,
        summary: String(p.summary || '').slice(0, 90),
        event_count: p.event_count || 0,
      }));
    const standingPrefs = (Array.isArray(preferencesList) ? preferencesList : [])
      .slice(0, 8)
      .map((p) => ({
        event_id: p.event_id,
        kind: KIND_LABELS[p.event_kind] || p.event_kind,
        title: String(p.title || '').slice(0, 65),
        summary: String(p.summary || '').slice(0, 110),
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
      '   - 【物理分离约束】必须如实保留候选中的 source_origin（"user_fact" | "tool_log" | "agent_output"），严禁将 "agent_output" 伪装成 "user_fact"！优先保留 user_fact 与 tool_log；若 user_fact 已足够回答问题，请直接丢弃低价值 agent_output（agent_output 至多保留 2 条）；',
      '   - 在 attribution 中明确标注来源主体（如“用户要求”、“技术决策”、“工具实测结果”、“助手过往推断”）；',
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
      '{"inject": bool, "status": "grounded"|"empty_for_time_window"|"no_relevant_hit", "preferences": [str], "memories": [{"event_id": str|null, "day": str, "occurred_at": str|null, "kind": str, "source_origin": "user_fact"|"tool_log"|"agent_output", "attribution": str, "summary": str, "source": str|null}], "related_paths": [str], "note": str}',
    ].join('\n');

    const stage2SystemPrompt = [
      ...baseRules,
      '你已经拿到展开后的完整记录（expanded_records），请直接给出最终综合判断，禁止再返回 need_more。',
      '仅返回 JSON：',
      '{"inject": bool, "status": "grounded"|"empty_for_time_window"|"no_relevant_hit", "preferences": [str], "memories": [{"event_id": str|null, "day": str, "occurred_at": str|null, "kind": str, "source_origin": "user_fact"|"tool_log"|"agent_output", "attribution": str, "summary": str, "source": str|null}], "related_paths": [str], "note": str}',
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
          coverage,
        }),
        maxTokens: 600,
        timeoutMs: 11000,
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
            maxTokens: 800,
            timeoutMs: 11000,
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
    return formatFallbackMemoryBlock(queryRes, gateError, coverage);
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
                const trimmedQuery = userQuery.slice(0, 1000);
                // Single-roundtrip combined push-context call (graceful fallback to legacy /query on older daemons)
                let queryRes = null;
                let daysList = [];
                let dayEvents = [];
                let projectsList = [];
                let workspaceDirectories = [];
                let preferencesList = [];
                let proceduralList = [];
                let foresightList = [];
                let scopedRulesList = [];
                let coverage = null;

                const pushResp = await callDaemonJson(daemonUrl, 'POST', '/push-context', {
                  body: {
                    query: trimmedQuery,
                    session_id: sessionId,
                    request_id: reqId,
                    cwd,
                    top_k: 8,
                    hydrate: false,
                  },
                  requestId: reqId,
                  signal: options.signal,
                  timeoutMs: 3500,
                });

                if (pushResp.status === 200 && pushResp.data?.query_result) {
                  queryRes = pushResp.data.query_result;
                  daysList = pushResp.data.days_overview || [];
                  dayEvents = pushResp.data.day_events || [];
                  projectsList = pushResp.data.projects || [];
                  workspaceDirectories = pushResp.data.workspace_directories || [];
                  preferencesList = pushResp.data.preferences || [];
                  proceduralList = pushResp.data.procedural || [];
                  foresightList = pushResp.data.foresight || [];
                  scopedRulesList = pushResp.data.scoped_rules || [];
                  coverage = pushResp.data.coverage || null;
                } else {
                  const qResp = await callDaemonJson(daemonUrl, 'POST', '/query', {
                    body: {
                      query: trimmedQuery,
                      session_id: sessionId,
                      request_id: reqId,
                      cwd,
                      top_k: 8,
                      hydrate: false,
                    },
                    requestId: reqId,
                    signal: options.signal,
                    timeoutMs: 3500,
                  });
                  queryRes = qResp.data;
                  const [dResp, pResp, prefResp] = await Promise.all([
                    callDaemonJson(daemonUrl, 'GET', '/days', { signal: options.signal, timeoutMs: 2000 }).catch(() => ({ data: [] })),
                    callDaemonJson(daemonUrl, 'GET', '/projects', { signal: options.signal, timeoutMs: 2000 }).catch(() => ({ data: { projects: [] } })),
                    callDaemonJson(daemonUrl, 'GET', '/preferences', { signal: options.signal, timeoutMs: 2000 }).catch(() => ({ data: { preferences: [] } })),
                  ]);
                  daysList = dResp.data || [];
                  projectsList = pResp.data?.projects || [];
                  workspaceDirectories = pResp.data?.workspace_directories || [];
                  coverage = pResp.data?.coverage || null;
                  preferencesList = prefResp.data?.preferences || [];
                }

                // 3-Tier Adaptive Fast-Path: eliminate auxiliary LLM latency on non-memory turns, crisp hits & compact overviews
                const fastEval = evaluateFastPathTier(trimmedQuery, queryRes, {
                  coverage,
                  dayEvents,
                  projects: projectsList,
                  workspaceDirectories,
                });
                let memoryBlock = '';
                if (fastEval.tier === 'skip') {
                  memoryBlock = '';
                } else if (fastEval.tier === 'fast_overview') {
                  memoryBlock = formatFastOverviewMemoryBlock({
                    dayEvents,
                    projects: projectsList,
                    workspaceDirectories,
                    preferences: preferencesList,
                    coverage,
                  });
                } else if (fastEval.tier === 'fast_inject') {
                  memoryBlock = formatFastPathMemoryBlock(queryRes, {
                    preferences: preferencesList,
                    scopedRules: scopedRulesList,
                    procedural: proceduralList,
                    foresight: foresightList,
                    coverage,
                  });
                } else {
                  memoryBlock = await judgeAndFormatMemory(
                    trimmedQuery,
                    queryRes,
                    daysList,
                    projectsList,
                    preferencesList,
                    options.signal,
                    sessionId,
                    currentRoute,
                    coverage,
                  );
                }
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

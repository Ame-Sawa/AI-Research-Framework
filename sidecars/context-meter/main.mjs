/**
 * Context Meter sidecar backend (read-only).
 * Reads <appData>/brain/<conversationId>/.system_generated/logs/transcript.jsonl
 * and serves live context token metrics to the auxiliary pane.
 */
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve as resolvePath, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { analyzeCodexForConversation, emptyCodexSummary } from './codex_usage.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ID_RE = /^[0-9a-f-]{8,}$/i;
const V1_RE = /^v1\/[A-Za-z0-9_-]{1,64}\/[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}\/[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;

function isValidId(id) {
  return typeof id === 'string' && !id.includes('..') && (ID_RE.test(id) || V1_RE.test(id));
}

function candidateAppDataDirs() {
  const dirs = [];
  const envOverride = process.env.ANTIGRAVITY_SIDECAR_APP_DATA_DIR;
  if (envOverride && existsSync(join(envOverride, 'brain'))) dirs.push(envOverride);

  const execData = process.env.ANTIGRAVITY_EXECUTABLE_DATA_DIR;
  if (execData) {
    let cur = execData;
    for (let i = 0; i < 6; i++) {
      const parent = dirname(cur);
      if (parent === cur) break;
      if (existsSync(join(parent, 'brain')) && !dirs.includes(parent)) {
        dirs.push(parent);
        break;
      }
      cur = parent;
    }
  }

  const fallback = join(homedir(), '.gemini', 'antigravity');
  if (existsSync(join(fallback, 'brain')) && !dirs.includes(fallback)) dirs.push(fallback);
  return dirs;
}

function resolveTranscriptInfo(convId) {
  if (!isValidId(convId)) return null;
  const parts = convId.split('/');
  for (const appData of candidateAppDataDirs()) {
    const brainRoot = resolvePath(appData, 'brain');
    const target = resolvePath(brainRoot, ...parts, '.system_generated', 'logs', 'transcript.jsonl');
    const prefix = brainRoot.endsWith(sep) ? brainRoot : brainRoot + sep;
    if (target.startsWith(prefix) && existsSync(target)) return { brainRoot, filePath: target };
  }
  return null;
}

function defaultContextLimit(model) {
  const m = String(model || '').toLowerCase();
  if (m.includes('gemini')) return 1_000_000;
  if (m.includes('claude')) return 200_000;
  if (m.includes('gpt-5') || m.includes('gpt-6') || m.includes('o3') || m.includes('o4')) return 256_000;
  return 1_000_000;
}

// Official Gemini Developer API paid-tier pricing (USD per 1M tokens)
function resolvePricing(model, contextTokens) {
  const m = String(model || '').toLowerCase();
  const longCtx = contextTokens > 200_000;
  if (m.includes('argon') || m.includes('carbon')) {
    return { label: 'Gemini 4 Carbon/Argon', input: 4.0, output: 20.0, cache: 0.2 };
  }
  if (m.includes('neon')) {
    return { label: 'Gemini 4 Neon', input: 3.0, output: 15.0, cache: 0.15 };
  }
  if (m.includes('hydrogen')) {
    return { label: 'Gemini 4 Hydrogen', input: 1.5, output: 7.5, cache: 0.075 };
  }
  if (m.includes('flash-lite') || m.includes('flash_lite') || m.includes('lite')) {
    return { label: 'Gemini Flash-Lite', input: 0.3, output: 2.5, cache: 0.03 };
  }
  if (m.includes('flash')) {
    return { label: 'Gemini Flash', input: 0.75, output: 3.75, cache: 0.075 };
  }
  if (m.includes('pro')) {
    return longCtx
      ? { label: 'Gemini Pro (>200K)', input: 4.0, output: 18.0, cache: 0.4 }
      : { label: 'Gemini Pro (≤200K)', input: 2.0, output: 12.0, cache: 0.2 };
  }
  if (m.includes('claude')) {
    return { label: 'Claude (参考)', input: 3.0, output: 15.0, cache: 0.3 };
  }
  return { label: 'Gemini 默认', input: 3.0, output: 15.0, cache: 0.15 };
}

const parseCache = new Map(); // path -> { mtimeMs, size, data }

export function analyzeTranscript(convId) {
  const info = resolveTranscriptInfo(convId);
  if (!info) {
    return { conversationId: convId || null, found: false, turns: [], codex: emptyCodexSummary() };
  }
  const { brainRoot, filePath } = info;
  let st;
  try {
    st = statSync(filePath);
  } catch {
    return { conversationId: convId, found: false, turns: [], codex: emptyCodexSummary() };
  }
  const hit = parseCache.get(filePath);
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) {
    return { ...hit.data, codex: analyzeCodexForConversation(brainRoot, convId) };
  }

  const raw = readFileSync(filePath, 'utf-8');
  const lines = raw.split(/\r?\n/);
  const turns = [];
  const stepCounts = { user: 0, planner: 0, tool: 0, error: 0, total: 0 };
  let totalInput = 0;
  let totalCacheRead = 0;
  let totalOutput = 0;
  let totalInputUsd = 0;
  let totalCacheUsd = 0;
  let totalOutputUsd = 0;
  let totalCacheSavedUsd = 0;
  const modelMap = new Map();
  let prevCtx = null;
  let compactionCount = 0;
  let sawPrSinceCheckpoint = true;
  let pendingCompaction = null;

  for (const line of lines) {
    if (!line.trim()) continue;
    let obj;
    try {
      obj = JSON.parse(line);
    } catch {
      continue;
    }
    stepCounts.total++;
    if (obj.type === 'USER_INPUT') stepCounts.user++;
    else if (obj.type === 'ERROR_MESSAGE') stepCounts.error++;
    else if (obj.type === 'CHECKPOINT') {
      const cpIn = Number(obj.input_tokens) || 0;
      const cpCache = Number(obj.cache_read_tokens) || 0;
      const cpOut = Number(obj.output_tokens) || 0;
      const cpCtx = cpIn + cpCache;
      const rawStep = obj.step_index === null || obj.step_index === '' ? NaN : Number(obj.step_index);
      const cpStep = Number.isInteger(rawStep) ? rawStep : turns.length;
      const cpAt = obj.created_at || null;
      if (sawPrSinceCheckpoint) {
        const preCtx = prevCtx !== null ? prevCtx : cpCtx;
        compactionCount++;
        pendingCompaction = {
          step: cpStep,
          createdAt: cpAt,
          preContextTokens: preCtx,
          summaryOutputTokens: cpOut,
          measuredPostTokens: null,
        };
        sawPrSinceCheckpoint = false;
      } else if (pendingCompaction) {
        pendingCompaction.step = cpStep;
        pendingCompaction.createdAt = cpAt;
        pendingCompaction.summaryOutputTokens = cpOut;
        if (cpCtx > 0) {
          pendingCompaction.measuredPostTokens = cpCtx;
          prevCtx = cpCtx;
        }
      }
    } else if (obj.type === 'PLANNER_RESPONSE') {
      stepCounts.planner++;
      const inputTokens = Number(obj.input_tokens) || 0;
      const cacheReadTokens = Number(obj.cache_read_tokens) || 0;
      const outputTokens = Number(obj.output_tokens) || 0;
      const contextTokens = inputTokens + cacheReadTokens;
      totalInput += inputTokens;
      totalCacheRead += cacheReadTokens;
      totalOutput += outputTokens;

      const rate = resolvePricing(obj.model, contextTokens);
      const inUsd = (inputTokens / 1_000_000) * rate.input;
      const cacheUsd = (cacheReadTokens / 1_000_000) * rate.cache;
      const outUsd = (outputTokens / 1_000_000) * rate.output;
      const turnUsd = inUsd + cacheUsd + outUsd;
      const savedUsd = (cacheReadTokens / 1_000_000) * Math.max(0, rate.input - rate.cache);
      totalInputUsd += inUsd;
      totalCacheUsd += cacheUsd;
      totalOutputUsd += outUsd;
      totalCacheSavedUsd += savedUsd;

      const mKey = obj.model || '(unknown)';
      let mAgg = modelMap.get(mKey);
      if (!mAgg) {
        mAgg = {
          model: mKey,
          pricingLabel: rate.label,
          calls: 0,
          inputTokens: 0,
          cacheReadTokens: 0,
          outputTokens: 0,
          costUsd: 0,
          cacheSavedUsd: 0,
        };
        modelMap.set(mKey, mAgg);
      }
      mAgg.calls++;
      mAgg.inputTokens += inputTokens;
      mAgg.cacheReadTokens += cacheReadTokens;
      mAgg.outputTokens += outputTokens;
      mAgg.costUsd += turnUsd;
      mAgg.cacheSavedUsd += savedUsd;

      let delta;
      let compacted;
      if (!sawPrSinceCheckpoint && pendingCompaction) {
        delta = contextTokens - pendingCompaction.preContextTokens;
        compacted = true;
      } else {
        delta = prevCtx === null ? contextTokens : contextTokens - prevCtx;
        compacted = prevCtx !== null && prevCtx > 10_000 && contextTokens < prevCtx * 0.75;
        if (compacted) compactionCount++;
      }
      prevCtx = contextTokens;
      sawPrSinceCheckpoint = true;
      pendingCompaction = null;

      const rawStep = obj.step_index === null || obj.step_index === '' ? NaN : Number(obj.step_index);
      const step = Number.isInteger(rawStep) ? rawStep : turns.length;

      turns.push({
        step,
        createdAt: obj.created_at || null,
        model: obj.model || '',
        inputTokens,
        cacheReadTokens,
        outputTokens,
        contextTokens,
        delta,
        compacted,
        cacheHitPct: contextTokens > 0 ? (cacheReadTokens / contextTokens) * 100 : 0,
        costUsd: turnUsd,
      });
    } else {
      stepCounts.tool++;
    }
  }

  const latest = turns.length ? turns[turns.length - 1] : null;
  const latestRate = latest ? resolvePricing(latest.model, latest.contextTokens) : null;
  const totalPrompt = totalInput + totalCacheRead;
  const data = {
    conversationId: convId,
    found: true,
    updatedAt: new Date(st.mtimeMs).toISOString(),
    fileBytes: st.size,
    model: latest?.model || '',
    defaultLimit: defaultContextLimit(latest?.model),
    pricing: latestRate,
    pendingCompaction,
    current: latest
      ? {
          contextTokens: latest.contextTokens,
          inputTokens: latest.inputTokens,
          cacheReadTokens: latest.cacheReadTokens,
          outputTokens: latest.outputTokens,
          estimatedNextTokens: latest.contextTokens + latest.outputTokens,
          cacheHitPct: latest.cacheHitPct,
          costUsd: latest.costUsd,
          step: latest.step,
          createdAt: latest.createdAt,
        }
      : null,
    totals: {
      calls: turns.length,
      inputTokens: totalInput,
      cacheReadTokens: totalCacheRead,
      outputTokens: totalOutput,
      overallCacheHitPct: totalPrompt > 0 ? (totalCacheRead / totalPrompt) * 100 : 0,
      compactionCount,
      cost: {
        totalUsd: totalInputUsd + totalCacheUsd + totalOutputUsd,
        inputUsd: totalInputUsd,
        cacheUsd: totalCacheUsd,
        outputUsd: totalOutputUsd,
        cacheSavedUsd: totalCacheSavedUsd,
      },
      byModel: [...modelMap.values()].sort((a, b) => b.costUsd - a.costUsd),
    },
    stepCounts,
    turns,
  };

  if (parseCache.size > 32) parseCache.delete(parseCache.keys().next().value);
  parseCache.set(filePath, { mtimeMs: st.mtimeMs, size: st.size, data });
  return { ...data, codex: analyzeCodexForConversation(brainRoot, convId) };
}

// Allow quick CLI self-test: `node main.mjs --test <conversationId>`
if (process.argv[2] === '--test') {
  const convId = process.argv[3] || '';
  console.log(JSON.stringify(analyzeTranscript(convId), null, 2));
  process.exit(0);
}

let SidecarApp, Response;
try {
  ({ SidecarApp, Response } = await import('sidecar_sdk'));
} catch {
  const sdkCandidates = [
    join(homedir(), '.gemini', 'config', 'node_modules', 'sidecar_sdk', 'index.mjs'),
    join(homedir(), '.gemini', 'antigravity', 'lib', 'node_modules', 'sidecar_sdk', 'index.mjs'),
  ];
  const sdkPath = sdkCandidates.find((p) => existsSync(p)) || sdkCandidates[0];
  ({ SidecarApp, Response } = await import(pathToFileURL(sdkPath).href));
}
const app = new SidecarApp();

app.page('/', () => new Response(readFileSync(join(__dirname, 'index.html'), 'utf-8'), {
  contentType: 'text/html; charset=utf-8',
  headers: { 'Cache-Control': 'no-store' },
}));

app.api(
  '/api/context',
  (data) => {
    const conv = data.conversationId || app.config.conversationId || '';
    return analyzeTranscript(conv);
  },
  'GET',
);

function findPythonw() {
  const envPy = (process.env.CONTEXT_METER_PYTHON || '').trim();
  if (envPy) return envPy;

  if (process.platform !== 'win32') {
    return 'python3';
  }

  const candidates = [];
  const condaPrefix = (process.env.CONDA_PREFIX || '').trim();
  if (condaPrefix) candidates.push(join(condaPrefix, 'pythonw.exe'));
  const localAppData = process.env.LOCALAPPDATA || join(homedir(), 'AppData', 'Local');
  for (const ver of ['Python313', 'Python312', 'Python311', 'Python310']) {
    candidates.push(join(localAppData, 'Programs', 'Python', ver, 'pythonw.exe'));
  }
  candidates.push(
    join(homedir(), 'anaconda3', 'pythonw.exe'),
    join(homedir(), 'miniconda3', 'pythonw.exe'),
  );
  for (const p of candidates) {
    if (existsSync(p)) return p;
  }
  return 'pythonw';
}

app.api(
  '/api/launch-overlay',
  (data) => {
    const rawConv = (data && data.conversationId) || app.config.conversationId || '';
    const conv = isValidId(rawConv) ? rawConv : '';
    const script = join(__dirname, 'overlay.py');
    if (!existsSync(script)) {
      return { ok: false, error: 'overlay.py not found' };
    }
    const pyw = findPythonw();
    const args = conv ? [script, '--conv', conv] : [script];
    const child = spawn(pyw, args, {
      cwd: __dirname,
      detached: true,
      windowsHide: true,
      stdio: 'ignore',
    });
    child.unref();
    return { ok: true, pid: child.pid || null };
  },
  'POST',
);

app.run();

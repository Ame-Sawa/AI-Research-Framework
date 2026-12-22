/**
 * Codex CLI usage discovery & rollout parser for AGY Context Meter sidecar.
 * Pure Node.js ES module (zero external dependencies, read-only).
 */
import { closeSync, existsSync, openSync, readdirSync, readFileSync, readSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve as resolvePath, sep } from 'node:path';

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const UUID_EXACT_RE = new RegExp(`^${UUID}$`, 'i');
const SESSION_LINE_RE = new RegExp(`^\\s*(?:\\d+:\\s*)?session id:\\s*(${UUID})\\s*$`, 'i');
const HEADER_LINE_RE = /^\s*(?:\d+:\s*)?(?:workdir:|model:|provider:|approval:|sandbox:|reasoning effort:|reasoning summaries:|openai codex\b|-{4,}\s*$)/i;
const LINE_NUM_PREFIX_RE = /^\s*\d+:\s*/;
const ROLLOUT_UUID_RE = new RegExp(`rollout-.*-(${UUID})\\.jsonl$`, 'i');
const TASK_STEP_RE = /^task-(\d+)\.log$/i;
const MINI_OR_NANO_RE = /(?:^|[-_])(?:mini|nano)(?:$|[-_])/i;
const PRICING_TABLE = [
  [/^gpt-5(?:\.\d+)?-nano(?:$|[-_])/i, false, 'GPT-5 nano (参考)', 0.05, 0.40, 0.005],
  [/^gpt-5(?:\.\d+)?-mini(?:$|[-_])/i, false, 'GPT-5 mini (参考)', 0.25, 2.00, 0.025],
  [/^gpt-5\.2(?:$|[-_])/i, true, 'GPT-5.2 (参考)', 1.75, 14.0, 0.175],
  [/^gpt-5\.1(?:$|[-_])/i, true, 'GPT-5.1 (参考)', 1.25, 10.0, 0.125],
  [/^gpt-5(?:$|-(?:codex|chat|preview|\d{4}))/i, true, 'GPT-5 (参考)', 1.25, 10.0, 0.125],
  [/^o4-mini(?:$|[-_])/i, false, 'o4-mini (参考)', 1.10, 4.40, 0.275],
  [/^o3-mini(?:$|[-_])/i, false, 'o3-mini (参考)', 1.10, 4.40, 0.55],
  [/^o3(?:$|[-_])/i, true, 'o3 (参考)', 2.00, 8.00, 0.50],
  [/^gpt-4\.1-mini(?:$|[-_])/i, false, 'GPT-4.1 mini (参考)', 0.40, 1.60, 0.10],
  [/^gpt-4\.1(?:$|[-_])/i, true, 'GPT-4.1 (参考)', 2.00, 8.00, 0.50],
];
const fileDiscoverCache = new Map(), trCache = new Map(), metaCache = new Map(), rolloutCache = new Map();
let rolloutIndex = new Map(), childrenByParent = new Map(), lastIndexRefreshMs = 0, lastCodexHome = '';
const pct = (part, total) => (total > 0 ? (part / total) * 100 : 0);

function cachedByStat(cache, fp, max, compute, stOpt) {
  let st = stOpt;
  if (!st) { try { st = statSync(fp); } catch { return null; } }
  const hit = cache.get(fp);
  if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) return hit.val;
  const val = compute(st);
  while (cache.size >= max) cache.delete(cache.keys().next().value);
  cache.set(fp, { mtimeMs: st.mtimeMs, size: st.size, val });
  return val;
}

export const emptyCodexSummary = () => ({
  sessionCount: 0, subagentCount: 0, runningCount: 0, totalCalls: 0, byModel: [], sessions: [],
  totals: { inputTokens: 0, cachedInputTokens: 0, totalPromptTokens: 0, outputTokens: 0, reasoningTokens: 0, peakContextTokens: 0, overallCacheHitPct: 0, knownCostUsd: 0, knownCacheSavedUsd: 0, pricedSessionCount: 0, unpricedSessionCount: 0 },
});
export function resolveCodexPricing(model) {
  const m = String(model || '').trim().toLowerCase();
  for (const [re, excludeMiniNano, label, input, output, cache] of PRICING_TABLE) {
    if (re.test(m) && (!excludeMiniNano || !MINI_OR_NANO_RE.test(m))) {
      return { known: true, label, input, output, cache };
    }
  }
  return { known: false, label: '订阅/无公开单价', input: null, output: null, cache: null };
}
function fallbackContextWindow(model) {
  const m = String(model || '').toLowerCase();
  return (m.includes('gpt-6') || m.includes('codex')) ? 258_400 : m.includes('gpt-5') ? 272_000 : (m.includes('o3') || m.includes('o4')) ? 200_000 : 256_000;
}

function readFdText(fp, maxBytes, stopAtNl) {
  let fd;
  try {
    fd = openSync(fp, 'r');
    const chunks = [];
    for (let pos = 0; pos < maxBytes; ) {
      const sz = Math.min(65536, maxBytes - pos), buf = Buffer.allocUnsafe(sz), n = readSync(fd, buf, 0, sz, pos);
      if (n <= 0) break;
      const slice = buf.subarray(0, n), nl = stopAtNl ? slice.indexOf(10) : -1;
      if (nl !== -1) { chunks.push(slice.subarray(0, nl)); break; }
      chunks.push(slice); pos += n;
    }
    return Buffer.concat(chunks).toString('utf-8');
  } catch { return ''; } finally { if (fd !== undefined) { try { closeSync(fd); } catch {} } }
}

function extractCodexIdsFromText(text, outSet) {
  if (!text) return;
  const lower = text.toLowerCase();
  const hasSessionId = lower.includes('session id:');
  const hasThreadStarted = lower.includes('thread.started') && lower.includes('thread_id');
  if (!hasSessionId && !hasThreadStarted) return;
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (hasSessionId) {
      const m = SESSION_LINE_RE.exec(line);
      if (m) {
        const start = Math.max(0, i - 12), end = Math.min(lines.length - 1, i + 6);
        let hits = 0;
        for (let j = start; j <= end; j++) {
          if (j === i) continue;
          if (HEADER_LINE_RE.test(lines[j]) && ++hits >= 2) break;
        }
        if (hits >= 2) outSet.add(m[1].toLowerCase());
      }
    }
    if (hasThreadStarted && line.includes('"thread.started"') && line.includes('"thread_id"')) {
      const stripped = line.replace(LINE_NUM_PREFIX_RE, '').trim();
      try {
        const obj = JSON.parse(stripped);
        if (obj && obj.type === 'thread.started' && typeof obj.thread_id === 'string' && UUID_EXACT_RE.test(obj.thread_id)) {
          outSet.add(obj.thread_id.toLowerCase());
        }
      } catch {}
    }
  }
}

function collectStrings(val, out) {
  if (typeof val === 'string') { if (val.length >= 36) out.push(val); }
  else if (Array.isArray(val)) for (const x of val) collectStrings(x, out);
  else if (val && typeof val === 'object') for (const v of Object.values(val)) collectStrings(v, out);
}

function safeConvDir(brainRoot, convId) {
  if (typeof convId !== 'string' || !convId || convId.includes('..')) return null;
  const root = resolvePath(brainRoot), target = resolvePath(root, ...convId.split('/'));
  return target.startsWith(root.endsWith(sep) ? root : root + sep) ? target : null;
}

function discoverInConvDir(convDir, role, discoveredMap) {
  const sysDir = join(convDir, '.system_generated');
  const record = (sid, step) => {
    const prev = discoveredMap.get(sid);
    if (!prev) { discoveredMap.set(sid, { agyStep: step, agySubagentRole: role }); return; }
    if (step !== null && (prev.agyStep === null || step < prev.agyStep)) prev.agyStep = step;
    if (!prev.agySubagentRole && role) prev.agySubagentRole = role;
  };
  const tasksDir = join(sysDir, 'tasks');
  if (existsSync(tasksDir)) {
    let files = []; try { files = readdirSync(tasksDir); } catch {}
    for (const name of files) {
      if (!name.endsWith('.log')) continue;
      const fp = join(tasksDir, name), sm = TASK_STEP_RE.exec(name), step = sm ? Number(sm[1]) : null;
      const ids = cachedByStat(fileDiscoverCache, fp, 1024, () => { const s = new Set(); extractCodexIdsFromText(readFdText(fp, 8192, false), s); return [...s]; }) || [];
      for (const sid of ids) record(sid, step);
    }
  }
  const trPath = join(sysDir, 'logs', 'transcript.jsonl');
  if (!existsSync(trPath)) return;
  const entries = cachedByStat(trCache, trPath, 128, () => {
    const out = []; let raw = ''; try { raw = readFileSync(trPath, 'utf-8'); } catch {}
    for (const line of raw.split(/\r?\n/)) {
      const lo = line.toLowerCase();
      if (!lo || (!lo.includes('session id:') && !lo.includes('thread.started'))) continue;
      let obj; try { obj = JSON.parse(line); } catch { continue; }
      if (obj.type !== 'SYSTEM_MESSAGE' && obj.type !== 'GENERIC') continue;
      const strs = [], s = new Set(), step = Number.isInteger(obj.step_index) ? obj.step_index : null;
      collectStrings(obj, strs);
      for (const str of strs) extractCodexIdsFromText(str, s);
      for (const sid of s) out.push({ sid, step });
    }
    return out;
  }) || [];
  for (const e of entries) record(e.sid, e.step);
}

function discoverConvTree(brainRoot, convId, role, discoveredMap, visitedConvs, depth = 0) {
  if (depth > 6 || typeof convId !== 'string' || !convId || visitedConvs.has(convId)) return;
  visitedConvs.add(convId);
  const convDir = safeConvDir(brainRoot, convId);
  if (!convDir || !existsSync(convDir)) return;
  discoverInConvDir(convDir, role, discoveredMap);
  const subDir = join(convDir, '.system_generated', 'subagents');
  if (!existsSync(subDir)) return;
  let files = []; try { files = readdirSync(subDir); } catch {}
  for (const name of files) {
    if (!name.endsWith('.json')) continue;
    try {
      const obj = JSON.parse(readFileSync(join(subDir, name), 'utf-8'));
      const subId = obj?.conversationId;
      if (!subId || visitedConvs.has(subId)) continue;
      const subRole = String(obj?.subagentDescriptor?.role || obj?.subagentDescriptor?.typeName || '') || role;
      discoverConvTree(brainRoot, subId, subRole, discoveredMap, visitedConvs, depth + 1);
    } catch {}
  }
}

function readSessionMeta(fp, st) {
  return cachedByStat(metaCache, fp, 1024, () => {
    const meta = { parentThreadId: null, depth: 0, subagentNickname: '', subagentPath: '' };
    const first = readFdText(fp, 524288, true).trim();
    if (!first) return meta;
    try {
      const sp = JSON.parse(first)?.payload?.source?.subagent?.thread_spawn;
      if (sp && typeof sp === 'object') {
        meta.parentThreadId = typeof sp.parent_thread_id === 'string' ? sp.parent_thread_id.toLowerCase() : null;
        meta.depth = Number(sp.depth) || 0;
        meta.subagentNickname = typeof sp.agent_nickname === 'string' ? sp.agent_nickname : '';
        meta.subagentPath = typeof sp.agent_path === 'string' ? sp.agent_path : '';
      }
    } catch {}
    return meta;
  }, st) || { parentThreadId: null, depth: 0, subagentNickname: '', subagentPath: '' };
}
function walkRolloutFiles(dir, bySid) {
  if (!existsSync(dir)) return;
  let ents; try { ents = readdirSync(dir, { withFileTypes: true }); } catch { return; }
  for (const ent of ents) {
    const full = join(dir, ent.name);
    if (ent.isDirectory()) { walkRolloutFiles(full, bySid); continue; }
    if (!ent.isFile() || !ent.name.endsWith('.jsonl')) continue;
    const m = ROLLOUT_UUID_RE.exec(ent.name); if (!m) continue;
    const sid = m[1].toLowerCase();
    if (bySid.has(sid)) continue;
    let st; try { st = statSync(full); } catch { continue; }
    bySid.set(sid, { filePath: full, st });
  }
}
function ensureRolloutIndex(requestedIds) {
  const now = Date.now(), codexHome = process.env.CODEX_HOME || join(homedir(), '.codex');
  const missing = requestedIds.some((id) => !rolloutIndex.has(id));
  if (codexHome === lastCodexHome && now - lastIndexRefreshMs < 5000 && !(missing && now - lastIndexRefreshMs > 500)) return;
  const bySid = new Map();
  walkRolloutFiles(join(codexHome, 'sessions'), bySid);
  walkRolloutFiles(join(codexHome, 'archived_sessions'), bySid);
  const nextIdx = new Map(), nextKids = new Map();
  for (const [sid, { filePath, st }] of bySid.entries()) {
    nextIdx.set(sid, filePath);
    const meta = readSessionMeta(filePath, st);
    if (meta.parentThreadId) {
      let arr = nextKids.get(meta.parentThreadId);
      if (!arr) { arr = []; nextKids.set(meta.parentThreadId, arr); }
      arr.push(sid);
    }
  }
  rolloutIndex = nextIdx; childrenByParent = nextKids; lastIndexRefreshMs = now; lastCodexHome = codexHome;
}
function extractTitle(content) {
  const txt = (typeof content === 'string' ? content : Array.isArray(content) ? content.map((p) => (typeof p?.text === 'string' ? p.text : '')).join('\n') : '').trim();
  if (!txt || txt.includes('<INSTRUCTIONS>') || txt.includes('<environment_context>') || txt.includes('<permissions instructions>') || txt.startsWith('# AGENTS.md')) return '';
  for (const line of txt.split(/\r?\n/)) { const c = line.trim().replace(/^#+\s*/, '').replace(/\s+/g, ' ').trim(); if (c) return c.length > 64 ? c.slice(0, 63) + '…' : c; }
  return '';
}

function parseRolloutFile(fp, sid = '') {
  return cachedByStat(rolloutCache, fp, 1024, (st) => {
    let raw = ''; try { raw = readFileSync(fp, 'utf-8'); } catch { return null; }
    const ownSid = sid || (ROLLOUT_UUID_RE.exec(fp)?.[1]?.toLowerCase() || '');
    let startedAt = '', lastTs = '', model = '', effort = '', title = '', latestTot = null;
    let turnOpen = false, hasLifecycle = false, lastTurnId = null;
    let contextWindow = 0, calls = 0, prevTot = 0, prevPrompt = 0, prevCached = 0, prevOutput = 0;
    let lastContextTokens = 0, peakContextTokens = 0;
    let accCostUsd = 0, accSavedUsd = 0, allPriced = true, anyPriced = false;
    const pricedLabels = new Set();
    for (const line of raw.split(/\r?\n/)) {
      if (!line.trim()) continue;
      let obj; try { obj = JSON.parse(line); } catch { continue; }
      if (typeof obj.timestamp === 'string' && obj.timestamp) lastTs = obj.timestamp;
      const p = obj.payload; if (!p || typeof p !== 'object') continue;
      if (obj.type === 'session_meta') {
        const metaSid = String(p.id || p.session_id || '').toLowerCase();
        if (!startedAt || (ownSid && metaSid === ownSid)) {
          startedAt = p.timestamp || obj.timestamp || startedAt;
          if (Number(p.context_window) > 0) contextWindow = Number(p.context_window);
        }
      } else if (obj.type === 'turn_context') {
        if (p.model) model = String(p.model);
        if (p.effort) effort = String(p.effort);
        const tid = p.turn_id != null ? String(p.turn_id) : '';
        if (tid && tid !== lastTurnId) {
          lastTurnId = tid;
          turnOpen = true;
          hasLifecycle = true;
        }
      } else if (obj.type === 'response_item' && !title && p.role === 'user') {
        title = extractTitle(p.content);
      } else if (obj.type === 'event_msg' && p.type === 'token_count' && p.info && typeof p.info === 'object') {
        const tot = p.info.total_token_usage;
        const curPrompt = Number(tot?.input_tokens) || 0;
        const curCached = Number(tot?.cached_input_tokens) || 0;
        const curOutput = Number(tot?.output_tokens) || 0;
        const curTot = Number(tot?.total_tokens) || (curPrompt + curOutput);
        const lastCtx = Number(p.info.last_token_usage?.input_tokens) || 0;
        if (curTot > prevTot) {
          calls++;
          const dPrompt = Math.max(0, curPrompt - prevPrompt);
          const dCached = Math.max(0, curCached - prevCached);
          const dUncached = Math.max(0, dPrompt - dCached);
          const dOutput = Math.max(0, curOutput - prevOutput);
          const r = resolveCodexPricing(model);
          if (r.known) {
            anyPriced = true;
            accCostUsd += (dUncached / 1e6) * r.input + (dCached / 1e6) * r.cache + (dOutput / 1e6) * r.output;
            accSavedUsd += (dCached / 1e6) * Math.max(0, r.input - r.cache);
            pricedLabels.add(r.label);
          } else {
            allPriced = false;
          }
          prevTot = curTot;
          prevPrompt = Math.max(prevPrompt, curPrompt);
          prevCached = Math.max(prevCached, curCached);
          prevOutput = Math.max(prevOutput, curOutput);
        }
        if (lastCtx > 0) { lastContextTokens = lastCtx; if (lastCtx > peakContextTokens) peakContextTokens = lastCtx; }
        if (Number(p.info.model_context_window) > 0) contextWindow = Number(p.info.model_context_window);
        latestTot = tot;
      } else if (obj.type === 'event_msg' && (p.type === 'task_started' || p.type === 'turn_started')) {
        const tid = p.turn_id != null ? String(p.turn_id) : '';
        if (tid) lastTurnId = tid;
        turnOpen = true;
        hasLifecycle = true;
      } else if (obj.type === 'event_msg' && (p.type === 'task_complete' || p.type === 'turn_aborted')) {
        turnOpen = false;
        hasLifecycle = true;
      }
    }
    const updatedAt = lastTs || new Date(st.mtimeMs).toISOString(), t0 = Date.parse(startedAt), t1 = Date.parse(updatedAt);
    const totalPromptTokens = Number(latestTot?.input_tokens) || 0, cachedInputTokens = Number(latestTot?.cached_input_tokens) || 0;
    const finalRate = resolveCodexPricing(model);
    let pricingKnown = false, pricingLabel = '订阅/无公开单价', costUsd = null, cacheSavedUsd = null;
    if (calls === 0) {
      pricingKnown = finalRate.known;
      pricingLabel = finalRate.label;
      costUsd = finalRate.known ? 0 : null;
      cacheSavedUsd = finalRate.known ? 0 : null;
    } else if (allPriced) {
      pricingKnown = true;
      pricingLabel = pricedLabels.size > 1 ? '多模型按轮计价 (参考)' : (finalRate.known ? finalRate.label : [...pricedLabels][0]);
      costUsd = accCostUsd;
      cacheSavedUsd = accSavedUsd;
    } else {
      pricingKnown = false;
      pricingLabel = anyPriced ? '含无公开单价模型' : '订阅/无公开单价';
      costUsd = null;
      cacheSavedUsd = null;
    }
    return {
      startedAt, updatedAt, durationSec: Number.isFinite(t0) && Number.isFinite(t1) ? Math.max(0, Math.round((t1 - t0) / 1000)) : 0,
      model, effort, title, calls, turnOpen, hasLifecycle, mtimeMs: st.mtimeMs,
      inputTokens: Math.max(0, totalPromptTokens - cachedInputTokens), cachedInputTokens, totalPromptTokens,
      outputTokens: Number(latestTot?.output_tokens) || 0, reasoningTokens: Number(latestTot?.reasoning_output_tokens) || 0,
      cacheHitPct: pct(cachedInputTokens, totalPromptTokens), lastContextTokens, peakContextTokens,
      contextWindow: contextWindow > 0 ? contextWindow : fallbackContextWindow(model),
      pricingKnown, pricingLabel, costUsd, cacheSavedUsd,
    };
  });
}

export function analyzeCodexForConversation(brainRoot, convId) {
  const convDir = safeConvDir(brainRoot, convId);
  if (!convDir || !existsSync(convDir)) return emptyCodexSummary();
  const discoveredMap = new Map();
  discoverConvTree(brainRoot, convId, '', discoveredMap, new Set(), 0);
  if (!discoveredMap.size) return emptyCodexSummary();
  ensureRolloutIndex([...discoveredMap.keys()]);

  const includedSet = new Set(discoveredMap.keys());
  const expandQueue = [...discoveredMap.keys()];
  while (expandQueue.length) {
    const pid = expandQueue.shift();
    for (const cid of childrenByParent.get(pid) || []) {
      if (!includedSet.has(cid)) {
        includedSet.add(cid);
        expandQueue.push(cid);
      }
    }
  }

  const getParentId = (sid) => {
    const fp = rolloutIndex.get(sid);
    return fp ? readSessionMeta(fp).parentThreadId : null;
  };
  const findAncestorInIncluded = (sid) => {
    const seen = new Set([sid]);
    let cur = getParentId(sid);
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      if (includedSet.has(cur)) return cur;
      cur = getParentId(cur);
    }
    return null;
  };

  const trueRoots = [];
  for (const sid of includedSet) {
    if (!findAncestorInIncluded(sid)) trueRoots.push(sid);
  }

  const nodeMap = new Map(), treeKids = new Map(), queue = [];
  for (const sid of trueRoots) {
    const info = discoveredMap.get(sid) || { agyStep: null, agySubagentRole: '' };
    const fp = rolloutIndex.get(sid), meta = fp ? readSessionMeta(fp) : { depth: 0, subagentNickname: '', subagentPath: '' };
    nodeMap.set(sid, {
      sessionId: sid, parentSessionId: null, depth: 0,
      subagentNickname: meta.subagentNickname, subagentPath: meta.subagentPath,
      agyStep: info.agyStep, agySubagentRole: info.agySubagentRole,
    });
    queue.push(sid);
  }
  while (queue.length) {
    const pid = queue.shift(), parent = nodeMap.get(pid);
    for (const cid of childrenByParent.get(pid) || []) {
      if (!includedSet.has(cid) || nodeMap.has(cid)) continue;
      const ownInfo = discoveredMap.get(cid);
      const fp = rolloutIndex.get(cid), meta = fp ? readSessionMeta(fp) : { depth: 0, subagentNickname: '', subagentPath: '' };
      const agyStep = ownInfo && ownInfo.agyStep !== null ? ownInfo.agyStep : parent.agyStep;
      const agySubagentRole = (ownInfo && ownInfo.agySubagentRole) || parent.agySubagentRole;
      const depth = meta.depth > parent.depth ? meta.depth : parent.depth + 1;
      nodeMap.set(cid, {
        sessionId: cid, parentSessionId: pid, depth,
        subagentNickname: meta.subagentNickname, subagentPath: meta.subagentPath,
        agyStep, agySubagentRole,
      });
      let arr = treeKids.get(pid); if (!arr) { arr = []; treeKids.set(pid, arr); }
      arr.push(cid); queue.push(cid);
    }
  }
  if (nodeMap.size < includedSet.size) {
    for (const sid of includedSet) {
      if (nodeMap.has(sid)) continue;
      const anc = findAncestorInIncluded(sid);
      const parent = anc ? nodeMap.get(anc) : null;
      const ownInfo = discoveredMap.get(sid) || { agyStep: null, agySubagentRole: '' };
      const fp = rolloutIndex.get(sid), meta = fp ? readSessionMeta(fp) : { depth: 0, subagentNickname: '', subagentPath: '' };
      if (parent) {
        const depth = meta.depth > parent.depth ? meta.depth : parent.depth + 1;
        nodeMap.set(sid, {
          sessionId: sid, parentSessionId: anc, depth,
          subagentNickname: meta.subagentNickname, subagentPath: meta.subagentPath,
          agyStep: ownInfo.agyStep !== null ? ownInfo.agyStep : parent.agyStep,
          agySubagentRole: ownInfo.agySubagentRole || parent.agySubagentRole,
        });
        let arr = treeKids.get(anc); if (!arr) { arr = []; treeKids.set(anc, arr); }
        arr.push(sid);
      } else {
        trueRoots.push(sid);
        nodeMap.set(sid, {
          sessionId: sid, parentSessionId: null, depth: 0,
          subagentNickname: meta.subagentNickname, subagentPath: meta.subagentPath,
          agyStep: ownInfo.agyStep, agySubagentRole: ownInfo.agySubagentRole,
        });
      }
    }
  }

  const now = Date.now(), built = new Map(), savedBySid = new Map();
  for (const [sid, n] of nodeMap.entries()) {
    const fp = rolloutIndex.get(sid), p = fp ? parseRolloutFile(fp, sid) : null;
    let status = 'empty';
    if (p) {
      const fresh = now - p.mtimeMs <= 90_000;
      status = p.hasLifecycle
        ? ((p.turnOpen && fresh) ? 'running' : (p.calls > 0 ? 'completed' : 'empty'))
        : (fresh ? 'running' : (p.calls > 0 ? 'completed' : 'empty'));
    }
    const fallbackTitle = n.subagentNickname ? `${n.subagentNickname}${n.subagentPath ? ` (${n.subagentPath})` : ''}` : `Codex ${sid.slice(0, 8)}`;
    const pricingKnown = p ? p.pricingKnown : false;
    const pricingLabel = p ? p.pricingLabel : '订阅/无公开单价';
    const costUsd = p ? p.costUsd : null;
    savedBySid.set(sid, (p && p.pricingKnown && p.cacheSavedUsd !== null) ? p.cacheSavedUsd : 0);
    built.set(sid, {
      sessionId: sid, parentSessionId: n.parentSessionId, depth: n.depth, subagentNickname: n.subagentNickname, subagentPath: n.subagentPath,
      agySubagentRole: n.agySubagentRole, agyStep: n.agyStep, model: p?.model || '', effort: p?.effort || '', title: p?.title || fallbackTitle,
      status, startedAt: p?.startedAt || '', updatedAt: p?.updatedAt || '', durationSec: p?.durationSec || 0, calls: p?.calls || 0,
      inputTokens: p?.inputTokens || 0, cachedInputTokens: p?.cachedInputTokens || 0, totalPromptTokens: p?.totalPromptTokens || 0,
      outputTokens: p?.outputTokens || 0, reasoningTokens: p?.reasoningTokens || 0, cacheHitPct: p?.cacheHitPct || 0,
      lastContextTokens: p?.lastContextTokens || 0, peakContextTokens: p?.peakContextTokens || 0, contextWindow: p?.contextWindow || 256_000,
      pricingKnown, pricingLabel, costUsd, foundRollout: Boolean(p),
    });
  }
  const cmpAsc = (a, b) => (a.startedAt || '').localeCompare(b.startedAt || '') || a.sessionId.localeCompare(b.sessionId);
  const sessions = [], visit = (s) => { sessions.push(s); for (const k of (treeKids.get(s.sessionId) || []).map((id) => built.get(id)).sort(cmpAsc)) visit(k); };
  for (const r of trueRoots.map((id) => built.get(id)).sort((a, b) => cmpAsc(b, a))) visit(r);
  const sum = emptyCodexSummary(), byModelMap = new Map(), t = sum.totals;
  for (const s of sessions) {
    if (s.depth === 0) sum.sessionCount++; else sum.subagentCount++;
    if (s.status === 'running') sum.runningCount++;
    sum.totalCalls += s.calls; t.inputTokens += s.inputTokens; t.cachedInputTokens += s.cachedInputTokens;
    t.totalPromptTokens += s.totalPromptTokens; t.outputTokens += s.outputTokens; t.reasoningTokens += s.reasoningTokens;
    if (s.peakContextTokens > t.peakContextTokens) t.peakContextTokens = s.peakContextTokens;
    if (s.pricingKnown) { t.pricedSessionCount++; t.knownCostUsd += s.costUsd || 0; t.knownCacheSavedUsd += savedBySid.get(s.sessionId) || 0; }
    else t.unpricedSessionCount++;
    const mKey = `${s.model || '(unknown)'}|${s.effort || ''}`;
    let g = byModelMap.get(mKey);
    if (!g) { g = { model: s.model || '(unknown)', effort: s.effort || '', sessions: 0, subagents: 0, calls: 0, inputTokens: 0, cachedInputTokens: 0, totalPromptTokens: 0, outputTokens: 0, reasoningTokens: 0, cacheHitPct: 0, pricingKnown: s.pricingKnown, pricingLabel: s.pricingLabel, costUsd: s.pricingKnown ? 0 : null }; byModelMap.set(mKey, g); }
    if (s.depth === 0) g.sessions++; else g.subagents++;
    g.calls += s.calls; g.inputTokens += s.inputTokens; g.cachedInputTokens += s.cachedInputTokens;
    g.totalPromptTokens += s.totalPromptTokens; g.outputTokens += s.outputTokens; g.reasoningTokens += s.reasoningTokens;
    if (!s.pricingKnown) {
      g.pricingKnown = false;
      g.costUsd = null;
      g.pricingLabel = s.pricingLabel;
    } else if (g.pricingKnown && s.costUsd !== null) {
      g.costUsd += s.costUsd;
    }
  }
  t.overallCacheHitPct = pct(t.cachedInputTokens, t.totalPromptTokens);
  sum.byModel = [...byModelMap.values()].map((g) => ({ ...g, cacheHitPct: pct(g.cachedInputTokens, g.totalPromptTokens) })).sort((a, b) => b.totalPromptTokens - a.totalPromptTokens);
  sum.sessions = sessions;
  return sum;
}

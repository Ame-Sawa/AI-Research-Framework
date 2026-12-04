# Schema、状态机与 Hook 精确契约

本文档冻结 `anti-drift-harness` 中全部配置文件、运行态账本与脚本接口契约，供编码实现、单测验证与后续调参对齐。

---

## 1. 项目配置文件：`.agents/DRIFT_GUARD.json`（可选）

位于项目根目录。若不存在，L1 使用内置默认值并自动探测存在的锚点文件（按顺序检查 `AGENTS.md`、`docs/architecture/master_plan.md`、`.agents/master_plan.md`）。

```json
{
  "schema_version": "1.0",
  "anchor_docs": ["AGENTS.md", "docs/architecture/master_plan.md"],
  "thresholds": {
    "steps_since_anchor_warn": 25,
    "context_tokens_warn": 120000,
    "context_tokens_critical": 220000,
    "max_patch_cycles_without_anchor": 4
  },
  "watched_extensions": [".py", ".cs", ".ts", ".tsx", ".cpp", ".hlsl"],
  "ignore_path_prefixes": [".agents/", "docs/", "tests/"],
  "lock_unlock_mode": "subagent_or_manual"
}
```

- 路径匹配全部归一化为 POSIX 风格（`/`，Windows 大小写不敏感）。
- 只要项目配置存在且有效，与默认值浅合并（缺省字段回退默认值）。

---

## 2. L2 平台期锁文件：`.agents/.gate_lock.json`（可选）

由 `experiment_gate.py`（或用户/项目脚本）写入，L1 在每次 `PreToolUse` 编辑前检查。

```json
{
  "schema_version": "1.0",
  "locks": {
    "scratch/stage_m3.py": {
      "route": "m3_heuristic",
      "reason": "连续 2 轮主指标增量 < 2.0 pp (14.9 -> 13.7 -> 14.9)",
      "locked_at": "2026-12-04T09:20:00Z",
      "unlock_requires": "subagent_review"
    }
  }
}
```

- 匹配规则：若 `edit_file` / `write_file` 的目标路径（相对工作区路径，或 basename 精确匹配当锁键不含 `/` 时）命中 `locks` 中任意键，则直接触发 L1 硬拦截 `deny`。
- 解锁规则：
  - 当 `PostToolUse` 观测到 `invoke_subagent` 调用（且 `lock_unlock_mode != "manual_only"`），自动在当前会话状态中标记 `subagent_reviewed_at`，对该会话临时放行**并在锁文件中记录已审查标记或清掉对应会话阻断**（为避免静默篡改仓库文件，优先在 L1 会话态 `reviewed_locks` 登记放行一次，同时提示若决定切新路线应清理锁文件）。

---

## 3. L1 运行态状态机（`~/.gemini/config/drift_guard_state/<ws>-<cid>.json`）

不写入任何业务仓库。单会话状态字段：

```json
{
  "steps_since_anchor": 0,
  "last_anchor_read_ts": 0.0,
  "last_warn_step": -999,
  "last_critical_warn_ts": 0.0,
  "patch_cycles": {
    "scratch/stage_m3.py": {
      "edits": 2,
      "runs_after_edit": 2,
      "pending_run": false
    }
  },
  "reviewed_lock_keys": {}
}
```

### 状态转移规则
1. **`PostToolUse(read_file)`**：
   - 若读取路径命中当前工作区任一 `anchor_doc`：`steps_since_anchor = 0`、`patch_cycles = {}`、`last_anchor_read_ts = now`。
2. **`PostToolUse(edit_file | write_file | replace_file_content | multi_replace_file_content | write_to_file)`**：
   - `steps_since_anchor += 1`。
   - 若目标文件后缀在 `watched_extensions` 且不以 `ignore_path_prefixes` 开头：
     - 标记 `patch_cycles[path].pending_run = True`，`edits += 1`。
3. **`PostToolUse(run_command)`**：
   - `steps_since_anchor += 1`。
   - 对所有 `pending_run == True` 的文件：`runs_after_edit += 1`、`pending_run = False`（记为完成 1 轮完整的 `edit → run` 迭代）。
4. **`PostToolUse(invoke_subagent)`**：
   - 记录当前 `.agents/.gate_lock.json` 中所有锁键的 `locked_at` 到 `reviewed_lock_keys[lock_key] = locked_at`，完成 L3 零上下文审查解锁；同时 `steps_since_anchor = 0`。

---

## 4. Hook 事件契约（`~/.gemini/config/hooks.json`）

- **`PreToolUse`**（matcher: `edit_file|write_file|replace_file_content|multi_replace_file_content|write_to_file`）：
  1. 优先检查 `.agents/.gate_lock.json`：若命中且未在 `reviewed_lock_keys` 中匹配相同 `locked_at`，返回 `{"decision": "deny", "reason": "..."}`（明确引导派发只读 `invoke_subagent(TypeName="research")` 做零上下文对抗审查）。
  2. 其次检查 `patch_cycles[path].runs_after_edit >= max_patch_cycles_without_anchor`：返回 `{"decision": "deny", "reason": "..."}`（明确列出 `anchor_docs` 路径，告知执行 `read_file` 后自动解锁）。
  3. 其余返回 `{"decision": "allow"}`。
- **`PreInvocation`**（全局）：
  - 读取状态中的 `steps_since_anchor`，并尝试读取 `~/.gemini/antigravity/brain/<cid>/.system_generated/logs/transcript.jsonl` 末 16 KB 提取最新一条含 `input_tokens`/`cache_read_tokens` 的总 token 数 `context_tokens`（找不到文件时为 `0`）。
  - 若 `context_tokens >= context_tokens_critical`（冷却期：至少间隔 180 秒或 5 步）：注入高水位警告（建议落盘并 `/compact` 或新开会话）。
  - 否则若 `steps_since_anchor >= steps_since_anchor_warn` 或 `context_tokens >= context_tokens_warn`（冷却期：距上次提醒 ≥ 10 步）：注入 3 行锚点文档提醒。
  - 其余返回 `{}`（零输出、零噪声）。
- **`PostToolUse`**（matcher: `read_file|run_command|edit_file|write_file|replace_file_content|multi_replace_file_content|write_to_file|invoke_subagent`）：
  - 更新状态并返回 `{}`。
- **Fail-open 原则**：任意解析/IO 异常静默捕获，返回 `{"decision": "allow"}`（`PreToolUse`）或 `{}`（其他事件）。

---

## 5. `install_hooks.py` 与 `experiment_gate.py` 契约

- **`install_hooks.py` CLI**：
  - `install`：备份 `~/.gemini/config/hooks.json` 为 `hooks.json.bak`（仅当存在时），复制 `scripts/drift_guard.py` 到 `~/.gemini/config/hooks/drift_guard.py`，在 `hooks.json` 中幂等写入顶级键 `"anti-drift-harness"`（不触碰其他键如 `"cross-session-sync"` / `"harness-guardrails"`）。
  - `uninstall`：仅删除 `hooks.json` 中的 `"anti-drift-harness"` 键与 `~/.gemini/config/hooks/drift_guard.py`。
  - `status`：输出是否已安装、脚本字节哈希是否与 Skill 源一致、`hooks.json` 挂载状态。
- **`experiment_gate.py` API & CLI**：
  - `record_and_check_gate(...)`：追加 JSONL 记录到 `experiments/ledger.jsonl`；按 `route` 检查最近连续 `patience`（默认 2）轮相对此前历史最佳 `primary_metric` 增量是否 `< min_gain`（默认 `2.0`），或任一 `guardrail` 违反 `guardrail_rules`；若触发，则写入 `.agents/.gate_lock.json` 锁定 `script_path`，打印最近 4 轮趋势表并返回非零码 `2`（CLI 模式）或 `GateResult(triggered=True, ...)`。
- **`relay_handoff.py` 无人值守接力契约**：
  - 依赖 `.agents/HANDOFF.md`（非空，可通过 `--summary/--rejected/--next-action` 生成）与 Antigravity 本地环境变量（`ANTIGRAVITY_LS_ADDRESS`、`ANTIGRAVITY_CSRF_TOKEN`、`ANTIGRAVITY_PROJECT_ID`、`ANTIGRAVITY_CONVERSATION_ID`）。
  - 标题默认格式：`[接力 #N] <项目名> · <中文主题>`（优先取 `--title`，否则自动从 `.agents/HANDOFF.md` 的「下一步」首行提取）。
  - 退出码矩阵：`0` 接力成功 / `2` 交接单缺失或为空 / `3` 命中未解除的 L2 平台期硬锁 / `4` 达到 `max_relays` 上限（状态落盘 `.agents/.relay_state.json`，`--reset` 清零）/ `5` 缺少本地服务环境变量 / `6` HTTP 调用失败。

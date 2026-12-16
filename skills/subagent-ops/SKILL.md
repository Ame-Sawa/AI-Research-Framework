---
name: subagent-ops
description: 跨 Codex、Antigravity 与 OpenCode 通用的多智能体工程协作流水线。当用户要求初始化协作目录（init）、拆解并行任务、冻结架构契约、派发只读侦察或多假设排障子智能体、使用 git worktree 隔离并行开发、或执行零上下文对抗审查与串行合并门禁时触发。
---

# Unified Subagent Engineering Operations (Codex + Antigravity + OpenCode Shared)

本工作区由 **Codex**、**Antigravity** 与 **OpenCode** 共同操作。严禁将全局任务状态寄托在任何单一客户端的聊天窗口或私有 UI 面板中——仓库主干下的 `.agent-ops/` 目录是跨工具唯一事实来源（SSoT）。

## 0. 宿主环境自适应准则（Runtime Auto-Adaptation）

无论当前由哪款客户端加载本技能，均须遵守共享底座铁律，并根据当前宿主环境自动启用对应执行原语：

- **三端通用底座铁律**：
  - **主工作区洁净保护**：主工作区（Main Checkout）仅用于接口契约设计（Commit 0）、更新 `.agent-ops/` 账本与最终串行合并；一切并行模块编码必须在 `../<repo>-worktrees/<TASK_ID>`（或 OpenCode 托管 Worktree）独立工作树内进行。
  - **跨端文件系统原子锁**：认领任何任务或执行主干合并前，必须通过 `mkdir <MAIN_REPO>/.agent-ops/locks/<LOCK_NAME>.lock` 原子抢锁（操作系统保证目录创建互斥），防止多端同时操作同一任务。
- **当运行于 Antigravity 桌面端时**：
  - **禁止 Artifact 状态孤岛**：在 Planning 模式下生成的 Implementation Plan / Task List 获批后，必须立即同步写入 `.agent-ops/ARCHITECTURE_CONTRACT.md` 与 `.agent-ops/TASK_LEDGER.json`，确保其他客户端随时可见。
  - **独立端口预览联调**：启动本地前端/API 服务或浏览器验证前，必须读取当前 Worktree 下 `.env.agent` 中的 `AGENT_TEST_PORT`（`18000 + offset`），严禁占用默认固定端口与后台任务冲突。
- **当运行于 Codex 桌面端 / CLI 时**：
  - **多线程沙盒与异步批处理**：优先认领正交后端/算法实现、单测补全与重构工单；可在桌面端将新线程工作目录绑定至对应 `<WORKTREE_PATH>`，或通过无头命令 `codex exec --full-auto -m gpt-6.3-astra -c model_reasoning_effort="medium" -C <WORKTREE_PATH> - < .agent-ops/briefs/<TASK_ID>.md` 批量推进（Gate 3 零上下文只读审查使用 `codex exec -s read-only -m gpt-6.3-astra -c model_reasoning_effort="high" -C <WORKTREE_PATH> - < <REVIEW_BRIEF>`）。
- **当运行于 OpenCode（Desktop / TUI / CLI）时**：
  - **原生 Worktree 与会话迁移**：优先使用 Code Mode 原生工具 `tools.opencode.worktree_create({ name })`、`tools.opencode.worktree_list()`、`tools.opencode.worktree_remove({ directory })` 管理隔离工作树，并在需要切换工作目录时调用 `tools.opencode.session.move({ directory })`（注意迁移在下一个安全边界生效，勿在同一次 `execute` 调用中混跑目标目录依赖工具）；在无 `bash` 的 Windows 环境下，使用 PowerShell / Python 直接生成 `.env.agent` 端口配置与复制本地 `.env`。
  - **原生异步 Subagent 调度**：`MODE_A_EXPLORE` 只读侦察优先通过 `subagent` 工具派生内置 `explore` 代理；`MODE_C_WORKTREE` / `MODE_D_RACE` 或多步独立任务派生 `general` 或自定义编码子代理（所有 subagent 默认后台异步运行，主控等待 `<background-result>` 自动回调，严禁轮询）；`MODE_B_REVIEW` 零上下文对抗审查可直接派生只读子代理（或自定义无写权限的 `reviewer` subagent）仅读取契约与 `git diff`。
  - **Code Mode 聚合与自动化**：跨多文件检索或并发工具调用优先用 `execute`（Code Mode）在沙箱内聚合结果后再返回主会话，降低上下文膨胀；如需定时巡检或超时看门狗，可使用 `tools.automation.create(...)`。
  - **内置浏览器预览联调（Desktop）**：需前端/UI 验收时，结合 `.env.agent` 中的 `AGENT_TEST_PORT` 启服后，优先通过 `tools.browser.*`（打开页面、DOM 快照、Console/Network 检查、截图）完成自动化验证。
  - **无头批处理（可选）**：当环境安装 `opencode` CLI 时，亦可通过 `opencode run --standalone --agent build` 执行无头任务或 CI 审查。

## 1. 幂等自举初始化工作流（init）

当用户要求“初始化子智能体协作目录”或检测到 `.agent-ops/TASK_LEDGER.json` 不存在时，执行以下幂等建库步骤（对已存在的契约与账本文件严禁覆盖）：

### 1.1 创建目录骨架与忽略规则

- 在主工作区创建 `.agent-ops/briefs`、`.agent-ops/handoffs`、`.agent-ops/locks` 与 `scripts/`。
- 检查 `.gitignore`，若未包含 `.agent-ops/locks/` 与 `.env.agent` 则追加写入。

### 1.2 生成 `.agent-ops/ARCHITECTURE_CONTRACT.md`（仅不存在时创建）

写入以下标准契约模板：

```markdown
# Frozen Architecture Contract (SSoT)
> 编码子智能体只读契约。严禁在 Worker 分支私自篡改公开签名；若发现契约无法闭环，立即停工并在交接报告标记 `BLOCKED_BY_CONTRACT`，退回主控在主干更新。

## 1. 全局冻结接口与数据结构签名
- （在拆解并行任务前，将共享 Schema / 函数签名 / 状态枚举 / 错误码冻结于此并提交 Commit 0）

## 2. 全局不可变工程红线（Invariants）
- 严禁修改或新建当前任务 `owned_paths` 白名单以外的任何业务文件。
- 严禁未经主控批准引入新第三方依赖或修改依赖锁文件（如 `package-lock.json`、`uv.lock`、`Cargo.lock`）。
- 严禁使用空异常捕获、`TODO: agent` 占位符或类型强转（如 `any`、`# type: ignore`）掩盖类型与契约冲突。
```

### 1.3 生成 `.agent-ops/TASK_LEDGER.json`（仅不存在时创建）

初始骨架为 `{"schema_version": "1.0", "updated_at": "2026-12-01T00:00:00Z", "tasks": []}`。每个子任务严格遵循以下 Schema：

```json
{
  "task_id": "TASK-001",
  "title": "高内聚子模块实现与定向单测",
  "topology": "MODE_A_EXPLORE | MODE_B_REVIEW | MODE_C_WORKTREE | MODE_D_RACE",
  "status": "BLOCKED | READY | CLAIMED | VERIFYING | REVIEWING | MERGE_QUEUED | MERGED | FAILED_ESCALATED",
  "assigned_engine": "any | codex | antigravity | opencode",
  "reviewer_engine": "cross | codex | antigravity | opencode",
  "depends_on": [],
  "owned_paths": ["src/module_a/**", "tests/module_a/**"],
  "forbidden_paths": ["src/core/**", ".agent-ops/ARCHITECTURE_CONTRACT.md"],
  "verification_cmd": "pytest tests/module_a -q",
  "heavy_resource": false,
  "max_tool_calls": 35,
  "retry_count": 0,
  "worktree_path": "",
  "brief_file": ".agent-ops/briefs/TASK-001.md",
  "handoff_file": ".agent-ops/handoffs/TASK-001.md",
  "heartbeat_at": ""
}
```

### 1.4 生成 `scripts/spawn-agent-worktree.sh`（Unix / Git Bash）或使用 OpenCode 原生 Worktree

> **OpenCode / Windows 无 Bash 环境适配**：在 OpenCode 中优先调用 Code Mode 原生工具 `tools.opencode.worktree_create({ name: "<TASK_ID>" })` 创建隔离工作树，并用 PowerShell / Python 复制 `.env.test`/`.env`、按任务哈希写入 `.env.agent`（`AGENT_TEST_PORT = 18000 + (zlib.crc32(task_id.encode()) % 500)`），无需强依赖 `.sh` 脚本与 Unix `ln -s`。在具备 Bash 的环境下生成以下脚本并执行 `chmod +x`：

自动补齐裸 `git worktree` 缺失的环境变量、依赖软链与隔离测试端口，防止子智能体因首次测试报环境错误而盲改配置：

```bash
#!/usr/bin/env bash
set -euo pipefail

TASK_ID="${1:?用法: ./scripts/spawn-agent-worktree.sh <TASK_ID> [BASE_BRANCH]}"
MAIN_REPO="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
BASE_BRANCH="${2:-$(git -C "${MAIN_REPO}" symbolic-ref --short HEAD 2>/dev/null || echo main)}"
WORKTREE_ROOT="${MAIN_REPO}/../$(basename "${MAIN_REPO}")-worktrees"
TARGET_DIR="${WORKTREE_ROOT}/${TASK_ID}"
BRANCH_NAME="agent/${TASK_ID}"

mkdir -p "${WORKTREE_ROOT}"
if [ ! -d "${TARGET_DIR}" ]; then
  if git -C "${MAIN_REPO}" show-ref --verify --quiet "refs/heads/${BRANCH_NAME}"; then
    git -C "${MAIN_REPO}" worktree add "${TARGET_DIR}" "${BRANCH_NAME}"
  else
    git -C "${MAIN_REPO}" worktree add -b "${BRANCH_NAME}" "${TARGET_DIR}" "${BASE_BRANCH}"
  fi
fi

# 1. 复制未入库的本地测试环境配置
for env_file in .env.test .env; do
  if [ -f "${MAIN_REPO}/${env_file}" ] && [ ! -f "${TARGET_DIR}/${env_file}" ]; then
    cp "${MAIN_REPO}/${env_file}" "${TARGET_DIR}/${env_file}"
    break
  fi
done

# 2. 软链语言级本地依赖缓存（无依赖变更时秒级就绪）
for dep_dir in node_modules .venv; do
  if [ -d "${MAIN_REPO}/${dep_dir}" ] && [ ! -e "${TARGET_DIR}/${dep_dir}" ]; then
    ln -s "${MAIN_REPO}/${dep_dir}" "${TARGET_DIR}/${dep_dir}"
  fi
done

# 3. 分配基于任务哈希的隔离测试端口，防双端并发端口冲突
PORT_OFFSET=$(( $(printf "%s" "${TASK_ID}" | cksum | awk '{print $1}') % 500 ))
AGENT_TEST_PORT=$(( 18000 + PORT_OFFSET ))
echo "AGENT_TEST_PORT=${AGENT_TEST_PORT}" > "${TARGET_DIR}/.env.agent"

echo "[OK] worktree=${TARGET_DIR} branch=${BRANCH_NAME} port=${AGENT_TEST_PORT}"
```

### 1.5 生成门禁脚本 `.agent-ops/verify-gate.sh`（及跨平台 `.agent-ops/verify-gate.py`）

通过 `--git-common-dir` 自动定位主工作区账本（在主仓或任意 Worktree 内均可直接调用），零 Token 消耗完成 Gate 1 与 Gate 2。

> **Windows / OpenCode 跨平台说明**：在无 `bash` 的 Windows 环境下，直接将下方内嵌 Python 逻辑独立保存为 `.agent-ops/verify-gate.py`（开头自行通过 `git rev-parse --git-common-dir` 推导 `LEDGER_FILE`），执行 `python .agent-ops/verify-gate.py <TASK_ID> [BASE_BRANCH]` 即可获得完全一致的 Gate 1 + Gate 2 校验（Windows 无 `flock` 时自动跳过加锁包装）。在具备 Bash 的环境下同时生成 `.agent-ops/verify-gate.sh` 并执行 `chmod +x`：

```bash
#!/usr/bin/env bash
set -euo pipefail

TASK_ID="${1:?用法: .agent-ops/verify-gate.sh <TASK_ID> [BASE_BRANCH]}"
BASE_BRANCH="${2:-main}"
MAIN_REPO="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
LEDGER_FILE="${MAIN_REPO}/.agent-ops/TASK_LEDGER.json"

python3 - "${TASK_ID}" "${BASE_BRANCH}" "${LEDGER_FILE}" <<'PY'
import fnmatch, json, re, subprocess, sys

task_id, base_branch, ledger_file = sys.argv[1], sys.argv[2], sys.argv[3]
with open(ledger_file, "r", encoding="utf-8") as f:
    ledger = json.load(f)
task = next((t for t in ledger.get("tasks", []) if t["task_id"] == task_id), None)
if not task:
    sys.exit(f"[GATE-FAIL] TASK_LEDGER.json 中未找到任务 {task_id}")

def match_any(path: str, patterns: list[str]) -> bool:
    norm = path.replace("\\", "/")
    for pat in patterns:
        if fnmatch.fnmatch(norm, pat):
            return True
        if pat.endswith("/**") and (norm == pat[:-3] or norm.startswith(pat[:-2])):
            return True
    return False

# 收集已提交差异、暂存/未暂存改动与未追踪新建文件
changed = set()
for cmd in [
    ["git", "diff", "--name-only", f"{base_branch}...HEAD"],
    ["git", "diff", "--name-only", "HEAD"],
    ["git", "ls-files", "--others", "--exclude-standard"],
]:
    out = subprocess.check_output(cmd, text=True).splitlines()
    changed.update(p.strip() for p in out if p.strip())

ignored_prefixes = (".agent-ops/", ".env.agent")
changed = {p for p in changed if not p.startswith(ignored_prefixes)}

owned = task.get("owned_paths", [])
forbidden = task.get("forbidden_paths", [])
for path in sorted(changed):
    if match_any(path, forbidden):
        sys.exit(f"[GATE1-FAIL] 触碰禁区路径: {path}")
    if owned and not match_any(path, owned):
        sys.exit(f"[GATE1-FAIL] 越界修改/新建文件: {path} (允许范围: {owned})")

# 扫描新增行中的冲突残留与典型低质占位符（Slop）
diff_text = subprocess.check_output(["git", "diff", "-U0", f"{base_branch}"], text=True)
slop_rules = [r"^\+<<<<<<<", r"^\+.*\bTODO:\s*agent\b", r"^\+\s*except\s*:\s*pass\b"]
for line in diff_text.splitlines():
    if line.startswith("+++"):
        continue
    if any(re.search(pat, line) for pat in slop_rules):
        sys.exit(f"[GATE1-FAIL] 检测到冲突标记或低质占位代码: {line[:120]}")

verify_cmd = task.get("verification_cmd", "").strip()
if not verify_cmd:
    sys.exit("[GATE2-FAIL] verification_cmd 未配置")
if task.get("heavy_resource") and subprocess.call(["which", "flock"], stdout=subprocess.DEVNULL) == 0:
    verify_cmd = f"flock /tmp/heavy-verify.lock bash -c {json.dumps(verify_cmd)}"

print(f"[GATE2-RUN] {verify_cmd}")
rc = subprocess.call(verify_cmd, shell=True)
if rc != 0:
    sys.exit(f"[GATE2-FAIL] 定向测试门禁未通过 (exit={rc})")
print(f"[GATE1+2 PASS] {task_id} 边界守卫与定向测试全部通过")
PY
```

## 2. 准入门禁、文件重叠度红线与安全拓扑选型

在拆解任务或派生任何子智能体前，必须通过正交独立性、读写解耦、隔离收益大于路由损耗三道检查，且单机同时活跃的写代码分支严控在 2–5 个以内：

### 2.1 按物理文件所有权（而非模糊功能点）计算重叠度

- **预测修改文件重叠度 < 20%**：直接启用 **模式 C（先契约后分治）**——先在主干完成 Commit 0 冻结共享接口契约，再跑 `spawn-agent-worktree.sh`（或 OpenCode 原生 `tools.opencode.worktree_create`）并行派发独立分支。
- **预测修改文件重叠度 20%–50%**：两阶段执行——第一阶段单智能体提取公共契约、基类与注册表合入主干；第二阶段分拆 Worktree 并行填充各自实现。
- **预测修改文件重叠度 > 50%**：严禁拆分并行写 Worker！强制退回单智能体串行开发，仅允许挂载只读探索（模式 A）与零上下文独立审查（模式 B）。

### 2.1.1 Commit 0 蓝图核销与性能防失真红线

- **禁止静默降级**：冻结 Commit 0 契约时，必须逐项核对上游设计方案中的核心架构承诺（如多节点/多卡并行、异步非阻塞流水线）；凡契约相对设计做了裁剪或降级，必须在契约与账本中显式标红并重估目标指标。
- **上下游供需核算（并发/吞吐任务必做）**：涉及 Producer-Consumer 流水线或性能优化任务时，Commit 0 与 Gate 3 必须做简要供需算术核对（上游产出速率 vs 下游消费速率），防止上游提速后全堵死在单点下游或同步主循环。
- **禁止缩水基准外推**：Brief 验收与 Handoff 报数若使用缩水尺度（短链路、小并发、少轮次/少迭代），必须显式注明缩水条件，严禁直接外推为生产吞吐；Gate 4 合入前主控必须显式消化 Handoff 中的 `RISKS` 警告。

### 2.2 四大标准协作拓扑与算力分级路由

| 拓扑代号 | 协作机制 | 推荐模型 / 思考深度 | 工具调用硬上限 |
| --- | --- | --- | --- |
| `MODE_A_EXPLORE` | 主控串行写代码，派生只读侦察子智能体查调用链、日志或 `docs/kb/` 文献 | 轻量高速档 / Low | 8–12 次 |
| `MODE_B_REVIEW` | 编码自检全绿后，拉起零前置历史的独立会话仅对照契约审计 `git diff` | 高推理档 / High | 15–20 次 |
| `MODE_C_WORKTREE` | Commit 0 冻结接口后，2–4 个编码 Worker 在各自 `git worktree` 正交实现 | 主力编码档 / Medium | 30–40 次 |
| `MODE_D_RACE` | 疑难 Bug 同时派生 3–5 个沙盒实例各验唯一排障假设，首个最小复现者胜出并终止其余 | 主力/高推理档 / Medium-High | 15–25 次 |

## 3. 四要素委派契约、执行纪律与上下文成本治理

### 3.1 原子抢锁与确定性状态流转

- 认领 `READY` 任务前执行 `mkdir <MAIN_REPO>/.agent-ops/locks/<TASK_ID>.lock`；若目录已存在说明另一工具实例正在处理，立即跳过。
- `TASK_LEDGER.json` 状态必须严格按以下顺序单向推进，严禁跳步：
  `BLOCKED -> READY -> CLAIMED -> VERIFYING -> REVIEWING -> MERGE_QUEUED -> MERGED`（累计 3 轮验证或审查未过则转入 `FAILED_ESCALATED` 挂起转人工）。

### 3.2 落盘「四要素委派契约」（`.agent-ops/briefs/<TASK_ID>.md`）

向编码子智能体派单时，必须先将以下四要素写入物理文件（避免口头指令丢失架构决策轨迹）：

```markdown
# TASK BRIEF: <TASK_ID> - <TITLE>

## 1. 目标与前置冻结契约（Objective & Frozen Contracts）
- 业务与输入输出行为：<2-3句话精确定义>
- 冻结接口真源：严格遵循 `.agent-ops/ARCHITECTURE_CONTRACT.md`，严禁私改签名或新增未约定全局状态。

## 2. 允许读写范围（Allowed Scope）
- 允许新建/修改白名单（owned_paths）：<精确列出目录/文件通配符>
- 只读切片参考路径：<列出参考文件；若涉及本地文献库，按 index.md -> wiki/ -> raw/ 行号切片查阅>

## 3. 明确排除与熔断红线（Explicit Exclusions）
- 严禁触碰路径：<forbidden_paths 及所有非白名单文件、依赖锁文件>
- 依赖与契约闭环禁令：禁止引入新第三方库；若发现冻结契约无法闭环，立即停工写入 `BLOCKED_BY_CONTRACT`，禁止用 `any` / `# type: ignore` 绕过。
- 工具调用硬上限：最多 <MAX_TOOL_CALLS> 次。

## 4. 验收门禁与防膨胀交接格式（Verification & Handoff）
1. 在当前 Worktree 执行 `<MAIN_REPO>/.agent-ops/verify-gate.sh <TASK_ID> <BASE_BRANCH>`（Windows / OpenCode 无 Bash 环境执行 `python <MAIN_REPO>/.agent-ops/verify-gate.py <TASK_ID> <BASE_BRANCH>`）直至退出码为 `0`。
2. 将完整设计说明、测试覆盖点写入 `<MAIN_REPO>/.agent-ops/handoffs/<TASK_ID>.md`。
3. 向主控会话仅返回 ≤ 200 字（150–300 tokens）的极简回执（严禁在对话中粘贴大段代码）：
   - `STATUS`: `DONE` | `BLOCKED_BY_CONTRACT` | `FAILED_VERIFY`
   - `MODIFIED_FILES`: 改动文件列表
   - `VERIFY_EXIT_CODE`: 门禁退出码与通过用例数
   - `HANDOFF_PATH`: `.agent-ops/handoffs/<TASK_ID>.md`
   - `RISKS`: 边界假设（1句话，无则填 `None`）
```

### 3.3 检索与上下文水位红线（防 Context Rot）

- **渐进切片检索**：强制遵循 `grep/rg 查符号行号 -> read 读取上下 80–100 行切片` 的漏斗，严禁无行号范围盲目全文读取长文件。
- **三级水位控制**：工作上下文维持在 40%–50% 黄金区间；达 60% 清理早期大段工具输出；逼近 75%–80% 完成当前原子 Commit 并更新账本后立即清空重开会话（保护静态前缀缓存命中率）。
- **心跳看门狗与精简输出**：单实例卡死超 20 分钟或同一报错连续重试 3 次立即中止；所有子智能体结论先行，禁止寒暄、禁止逐行复述代码改动。

## 4. 四道确定性验收门禁与串行合并队列（Refinery）

任何子分支合入主干前必须依次闯过四关：

- **Gate 1（静态契约与文件越界守卫） & Gate 2（秒级定向单测）**：
  在对应 Worktree 运行 `.agent-ops/verify-gate.sh <TASK_ID> <BASE_BRANCH>`（Windows / OpenCode 无 Bash 环境运行 `python .agent-ops/verify-gate.py <TASK_ID> <BASE_BRANCH>`），全绿后将账本状态置为 `REVIEWING`。
- **Gate 3（零上下文对抗性审查 — 优先跨端交叉互审）**：
  - **会话隔离**：优先由另一款客户端审查（Codex / Antigravity / OpenCode 交叉互审；单端运行时必须开启零前置对话历史的全新独立会话）。
  - **唯一输入**：仅读取 `.agent-ops/ARCHITECTURE_CONTRACT.md` 与 `git diff <BASE_BRANCH>...agent/<TASK_ID>`（必要时只读切片查阅上下文，严禁改代码）。
  - **五大重点猎杀项**（明确跳过纯个人代码风格吹毛求疵 `skip style`）：
    1. **契约与边界违约**：越权改动非所属模块、破坏公开接口签名或状态机确定性。
    2. **隐式假设与静默吞错**：空 `catch` 掩盖脏数据、竞态条件、边界空指针、资源未释放。
    3. **测试欺骗（Test Gaming）**：删除原有断言、弱化校验条件，或直接 Mock 掉被测核心逻辑本身来凑通过率。
    4. **低质代码膨胀（Slop）**：死代码、未复用仓内已有工具函数重复造轮子、多余的空壳抽象层。
    5. **尺度与架构失真（并发/性能任务）**：存在单点同步阻塞导致上游饿死、缩水尺度测试冒充生产基准，或未核销的设计能力静默降级。
  - **默认信任模型与非目标豁免（Default Non-Goals）**：除非契约明确声明为**公网多租户服务**或**实盘资金链路**，单机工程/研究任务默认豁免：① 假设本机敌手手改本地刚落盘文件/账本/symlink TOCTOU 或同进程反射/`str` 子类投毒的对抗假设；② 低于业务物理尺度的浮点末位差异（如 `< 1e-6`）与脱离实际尺度的纯人造极端输入；③ 与核心正确性无关的二次防造假胶水。上述项最多记为非阻断 `P2_NIT`，严禁升格为 `P0/P1` 阻断。
  - **裁决与单调收敛**：将审查报告写入 `.agent-ops/handoffs/<TASK_ID>-review.md`，输出 `VERDICT: APPROVE | REQUEST_CHANGES` 与 `[P0_BLOCKER | P1_MAJOR | P2_NIT] 文件:行号 — 问题 | 最小修复指令`。存在任何真 `P0/P1` 必须打回原 Worktree 彻底修完绝不放水；**仅剩 `P2_NIT` 时直接 `APPROVE` 留档放行，严禁为追“0 P2”反复重审**。`R2+` 复审强制声明 `DIFF_SCOPED_REAUDIT`（仅核验上轮 `P0/P1` 关闭与本次修复 Diff 无新真 `P0/P1` 回归，常规复审优先降档 `medium`，禁止对未改动区发散挖洞）；累计 3 次真 `P0/P1` 仍未闭合转 `FAILED_ESCALATED` 交人工。
- **Gate 4（Refinery 单线程串行合并回归）**：
  - 获得 `APPROVE` 后状态置为 `MERGE_QUEUED`，先抢占全局合并锁 `mkdir <MAIN_REPO>/.agent-ops/locks/REFINERY.lock`（保证双端绝对串行合流）。
  - 在 Worktree 内执行 `git rebase <BASE_BRANCH>` 并跑通跨模块全量集成门禁；全绿后切回干净主工作区执行快进合入（`git merge --ff-only agent/<TASK_ID>`）。
  - 将账本状态更新为 `MERGED`（同时检查并解锁下游依赖它的 `BLOCKED` 任务为 `READY`），执行 `git worktree remove`（在 OpenCode 中优先调用 `tools.opencode.worktree_remove`）销毁临时目录，并清理 `<TASK_ID>.lock` 与 `REFINERY.lock`。

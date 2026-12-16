---
name: anti-drift-harness
description: 面向超长会话与算法/工程迭代的自动化防漂移门禁体系（Anti-Drift Harness）。用于：(1) 在任意机器一键部署、升级、卸载或巡检全局 L1 防漂移 Hook（drift_guard.py）；(2) 为具体项目初始化 L2 实验账本与平台期门禁（.agents/DRIFT_GUARD.json + experiment_gate.py）；(3) 复盘并向用户解释这套防漂移框架的设计动机、文献依据、触发/解锁状态机与已知物理边界。
---

# Anti-Drift Harness（自动化防漂移门禁体系）

本 Skill 是三层防漂移门禁的**唯一真源（SSoT）**。`~/.gemini/config/hooks/drift_guard.py` 仅作为安装脚本部署出去的运行副本；任何升级、迁移新机器或事后复盘，均以本目录为准。

## 1. 适用场景与触发

- **新机器部署 / 本机升级 / 卸载 / 巡检**：通过 `scripts/install_hooks.py` 幂等管理 `~/.gemini/config/hooks.json` 与三组全局 Hook 脚本（`drift_guard.py`、`guardrails.py`、`session_sync.py`）。
- **项目接入 L2 实验门禁**：为 RL、调参、架构攻坚或长周期迭代项目配置 `.agents/DRIFT_GUARD.json` 与 `scripts/experiment_gate.py`。
- **原理解释与复盘**：当用户询问“这套门禁当初为什么这么设计、怎么改阈值、触发后为什么拦我、为什么不能直接从 Hook 拉起子 Agent”时，读取 `references/design-rationale.md` 与 `references/schema-and-contracts.md` 准确作答。
- **编写或大改锚点文档（`anchor_docs`）**：新建或修订项目总纲、架构契约、评测基准或方法论文档前，必读 `references/anchor-doc-contract.md` 核对 5 条通用硬契约（验收与诊断豁免分离、载体否决与原则保留分离、正反例成对、探索期绝对标尺与压缩期恢复率分栏、0-token 字面压力测试），确保护栏同时防住“文档写偏”与“执行跑偏”。
- **重大路线分歧与防顺从盲审**：日常小节已常驻全局规则；遇重大架构取舍、跨家族解锁/转向审计或需复盘防顺从校准原理时，查阅 `references/epistemic-vigilance.md` 获取文献依据、匿名方案 A/B 并排盲审 Prompt 模板、**跨家族审计去权威化 + 第 0 节 `Stage-Gate Pre-Check` + 执行/解读分离契约**及 2×2 区分度回归用例。
- **搭建或开跑自治探索 / 多岛进化流水线（AIDE / FunSearch / AlphaEvolve 类）**：动工或启动长波前必读 `references/autonomous-exploration-gates.md`，强制过 **Identity Seed 零改动复现基线、1-Node 沙箱开箱活检、起跑系统性退化早停熔断、契约壳与算法变异区物理隔离** 4 道硬闸门。

## 2. 三层纵深架构速览

| 层级 | 组件 | 职责 | 触发与解锁 |
| :--- | :--- | :--- | :--- |
| **L1 · 全局 Hook 引擎** | `scripts/drift_guard.py` → `~/.gemini/config/hooks/drift_guard.py` | 监听 `PostToolUse` / `PreInvocation` / `PreToolUse`，跨项目零侵入追踪锚点失忆、上下文水位、单文件连续“改-跑”循环与 L2 锁文件 | 软提醒走 `PreInvocation` 注入；硬拦截走 `PreToolUse` `deny`；`PostToolUse` 真实观测到 `read_file` 或 `invoke_subagent` 后自动清零解锁 |
| **L2 · 项目级实验门禁** | `.agents/DRIFT_GUARD.json` + `scripts/experiment_gate.py` | 记录每轮实验主指标与耦合护栏至 `experiments/ledger.jsonl`；连续平台期或护栏违约时自动写 `.agents/.gate_lock.json` 与 L1 联动 | 仅锁定陷入平台期的旧脚本，不锁新架构文件；通过 L3 零上下文审查或删除锁条目解锁 |
| **L3 · 零上下文对抗审查 & 自动接力** | 复用只读 `research` Subagent + `scripts/relay_handoff.py` | ① 打破主会话 150k+ token 下的自我增强偏置，输出二元 `PASS/FAIL`；② 达到 `220k` 高危水位时，将阶段结论落盘 `.agents/HANDOFF.md` 并调用 `ConversationService/CreateConversation` 自动开启全新 0-token 中文命名接力会话 | 仅在触发重熔断/L2 锁或 `220k` 水位时触发；内置 L2 锁互锁与 `max_relays=5` 防失控上限 |

## 3. 标准操作流（SOP）

### 3.1 安装 / 升级 / 卸载 / 巡检 L1 全局 Hook

在任意支持 Antigravity Hooks（`~/.gemini/config/hooks.json`）的机器上运行：

```powershell
# 1. 先跑全套单测验活
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\test_drift_guard.py"
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\test_guardrails.py"
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\test_install_hooks.py"

# 2. 幂等安装（自动备份原 hooks.json，复制 drift_guard.py / guardrails.py / session_sync.py 并安全合并配置）
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\install_hooks.py" install

# 3. 查看当前安装与配置状态
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\install_hooks.py" status

# 4. 无痕卸载（仅移除本工具管理的 Hook 组与副本脚本，保留其他 Hook）
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\install_hooks.py" uninstall
```

> 默认不污染任何业务仓库：L1 运行态状态文件统一存放在 `~/.gemini/config/drift_guard_state/`。

### 3.2 为具体项目接入 L2 实验账本门禁

1. 复制 `templates/DRIFT_GUARD.example.json` 至目标项目的 `.agents/DRIFT_GUARD.json`，按项目实际路径填好 `anchor_docs`（总纲与方法论文档）和自定义阈值。
2. 如项目涉及 RL/调参/迭代实验，将 `scripts/experiment_gate.py` 拷入项目 `scripts/`，在评测脚本末尾调用：
   ```python
   from experiment_gate import record_and_check_gate
   record_and_check_gate(
       workspace_root=".",
       route="m3_heuristic",
       script_path="scratch/stage_m3.py",
       primary_metric=14.9,
       guardrails={"survival": 90.0, "latency_ms": 172.0},
       guardrail_rules={"survival": (">=", 75.0), "latency_ms": ("<=", 50.0)},
   )
   ```
3. 若连续 `2` 轮同路线相对历史最高主指标增量 `< 2.0` 或任一护栏违约，脚本自动写入 `.agents/.gate_lock.json` 并以 `exit 2` 退出；L1 Hook 随即物理阻断对该脚本的后续 `edit_file`。

### 3.3 达到 `220k` 水位的无人值守自动接力（Relay Handoff）

当 `PreInvocation` 提示上下文进入 `220k+` Context Rot 高危区时，无需停下来等待人工手动 `/compact`：

```powershell
python -X utf8 "$env:USERPROFILE\.codex\skills\anti-drift-harness\scripts\relay_handoff.py" `
  --workspace . `
  --title "M3 蒙特卡洛前瞻验证" `
  --summary "存活率 90% 达标，启发式脚本已冻结" `
  --rejected "连续 4 轮局部调阈值均 < 2 pp 增益" `
  --next-action "按总纲 v3.0 实现零魔法系数的 PrepVM 蒙特卡洛前瞻上限测试"
```

- 自动以 `[接力 #N] <项目名> · <中文主题>` 命名新会话（未传 `--title` 时自动从 `.agents/HANDOFF.md` 提取可读中文主题），默认继承项目 ID 与当前会话实际模型（`inherit`，读取失败回退 `gemini-4-neon-medium`）。
- **双安全锁**：若存在未解除的 L2 平台期硬锁（`exit 3`）或已达 `max_relays` 上限（默认 `5`，`exit 4`），拒绝继续自动接力并强制交回人类复核；确认无误后可用 `--reset` 重置接力计数。

### 3.4 触发拦截后的标准处置（严禁绕过）

- **命中“打地鼠熔断”**：执行 `read_file` 读取 `reason` 列出的任一锚点文档，对照总纲红线判断是否应停手切架构；`read_file` 完成后 L1 自动清零计数放行。
- **命中“L2 平台期硬锁”**：严禁直接删锁继续微调。必须先派发只读 `research` 子代理，仅传入 `anchor_docs` + `ledger.jsonl` 最近 5 条 + 当前脚本 diff，做零上下文对抗审查；审查须固定核验一项**非物理妥协反拷问**——盘点当前方案中写死的上限或裁剪条件，区分哪些是业务/物理硬约束，哪些只是迁就当前慢实现或迎合单边护栏的临时妥协，并评估优化实现以解除截断是否可直接破除瓶颈；收到审查结论后（`PostToolUse` 观测到 `invoke_subagent` 或按审查结果切新脚本），再推进下一步。

## 4. 深入参考

- 设计动机、真实事故复盘与文献依据：[references/design-rationale.md](references/design-rationale.md)
- 配置文件 Schema、状态机与 Hook 契约：[references/schema-and-contracts.md](references/schema-and-contracts.md)
- 锚点文档编写与修订通用契约（防 LLM 误读与规则空子）：[references/anchor-doc-contract.md](references/anchor-doc-contract.md)
- 认知警觉、防顺从匿名盲审模板与 2×2 区分度验收：[references/epistemic-vigilance.md](references/epistemic-vigilance.md)
- 自治探索与进化流水线 4 道防空转硬闸门：[references/autonomous-exploration-gates.md](references/autonomous-exploration-gates.md)
- 大范式组合治理门禁（1A 前沿立项 → 1B 红线初审 → 懒建 MVP 基座 → ≤3 Family 早停上限 → 冻结公共记分牌）：[references/paradigm-portfolio-gates.md](references/paradigm-portfolio-gates.md)
- 协同护栏说明：超长上下文下的 `manage_task(status)` 高频忙等轮询退化（如挂完 `schedule` 后仍连续轮询导致空转烧额度）由全局确定性硬护栏 `~/.gemini/config/hooks/guardrails.py`（Rule 6：45 秒内同 `TaskId` 超过 2 次直接 `PreToolUse` 硬熔断）兜底。

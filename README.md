# AI-Research-Framework

面向个人科研、文献沉淀与工程落地的跨设备 Agent 研究与编程底座（适配 **Codex**、**Antigravity** 与 **OpenCode** 桌面端 / CLI）。

本仓库将 **五套正交技能 + 三端全局协作规则 + 运行时防漂移/跨会话同步 Hook + Antigravity 上下文监控 Sidecar + 一键 Bootstrap 脚本** 整合为从**原始资料解析 → 联邦知识库编译 → 规格驱动工程设计 → 多智能体并行交付 + 运行时防漂移护栏与上下文实时观测**的完整闭环，便于在任意新主机上快速搭建统一底座。

---

## 整体架构

```mermaid
flowchart LR
    A["原始文献 / 文档<br/>PDF · 图片 · HTML · Office"] -->|"1. 解析 & OCR"| B["mineru<br/>高保真 Markdown + 定位符"]
    B -->|"2. Tier 0/1 入库 & 编译"| C["knowledge-base<br/>KB_HUB · wiki/ · 只读 raw/"]
    C -->|"3. 对齐 baseline & 核验原文"| D["kb-engineering<br/>可执行 specs/ 规格书"]
    D -->|"4. 契约冻结 & Worktree 并行"| E["subagent-ops<br/>多智能体开发 · 审查 · 合并"]
    E -.->|"工程踩坑 & 决策反哺"| C
    F["anti-drift-harness + 全局规则<br/>L1 Hook · 硬护栏 · 跨会话同步 · L2/L3 门禁"] -.->|"运行时防漂移与同步"| D
    F -.->|"阻断长会话失忆、打地鼠与红队空转"| E
```

| 层级 | 组件 | 核心职责 | 触发时机 |
| :--- | :--- | :--- | :--- |
| **文档解析层** | [`mineru`](skills/mineru/SKILL.md) | 本地 / Colab 文档解析、OCR、表格与公式提取、分页续读与稳定 `doc:...` 定位符引用 | 阅读、转换、检索或引用 PDF / 扫描件 / Office / HTML 等非纯文本文档 |
| **知识底座层** | [`knowledge-base`](skills/knowledge-base/SKILL.md) | 跨领域联邦知识库全生命周期管理（`KB_HUB.md`、Pre-Ingest 门禁、Tier 0/1 懒解析、`wiki/` 专题编译、`rg` / `qmd` 检索、`lint_kb.py` 巡检） | 初始化知识库、批量迁入文献、懒解析编译、跨学科查资料与一致性巡检 |
| **工程消费层** | [`kb-engineering`](skills/kb-engineering/SKILL.md) | 叠加在 `knowledge-base` 之上：对齐 `baseline/` 约束、强制回查 `raw/docs/` 原文核验精确规格、先出 `specs/` 规格书再编码并反哺 `wiki/` | 技术选型、架构设计、模块开发、协议/公式边界核对与排障 |
| **协作交付层** | [`subagent-ops`](skills/subagent-ops/SKILL.md) | 跨 Codex、Antigravity 与 OpenCode 共享的多智能体工程流水线：`.agent-ops/` 唯一事实源、原子锁、Worktree 隔离开发、Gate 3 零上下文对抗审查（含单机 Non-Goals 与 `DIFF_SCOPED_REAUDIT` 单调收敛）与串行合并 | 初始化协作目录、拆解并行任务、冻结接口契约、多智能体并行开发与审查合并 |
| **防漂移与同步层** | [`anti-drift-harness`](skills/anti-drift-harness/SKILL.md) | 三层防漂移门禁 + 确定性硬护栏 + 跨会话同步：全局 L1 Hook（`drift_guard.py` 锚点脉冲/打地鼠熔断/只读审计连续轮次校准）、确定性硬护栏（`guardrails.py` 忙等轮询熔断/大文件保护/只读 `kb/raw/` 保护）、跨会话实时同步（`session_sync.py`）、项目级 L2 实验平台期锁、大范式组合治理门禁与 L3 零上下文盲审 / `220k` 自动接力 | 新机器一键部署/卸载/巡检全部全局 Hook、接入 L2 实验门禁、编写锚点文档、执行防顺从盲审与大范式组合探索 |
| **全局规则与跨会话层** | [`configs/`](configs/) | 三端全局协作规则模板（Antigravity `GEMINI.md`、Codex `AGENTS.md`、OpenCode `AGENTS.md` + `opencode.jsonc`）以及跨平台 Codex `SessionStart` Hook（自动注入 `.agents/RECENT_CHANGES.md`） | 新主机 Bootstrap 初始化三端一致的协作纪律与跨会话交接 |
| **上下文观测层** | [`sidecars/context-meter`](sidecars/context-meter/README.md) | Antigravity 只读上下文监控 Sidecar（辅助侧栏 Web UI + 可选 PySide6 悬浮胶囊/标题栏停靠）：实时展示当前会话上下文 Token 占用、Prompt Cache 命中率、压缩事件、逐轮曲线、估算费用与关联 Codex CLI 用量 | 长会话监控上下文水位、评估缓存命中率、决定 `/compact` 或 `220k` 接力时机 |

---

## 仓库目录结构

```text
AI-Research-Framework/
├── README.md
├── .gitattributes                                # 固定 install.sh 使用 LF 换行
├── install.ps1                                   # Windows 技能同步 & 一键 Bootstrap 脚本
├── install.sh                                    # macOS / Linux 技能同步 & 一键 Bootstrap 脚本
├── configs/                                      # 三端全局规则与 Codex SessionStart Hook
│   ├── antigravity/
│   │   └── GEMINI.md                             # Antigravity 全局规则模板
│   ├── codex/
│   │   ├── AGENTS.md                             # Codex 全局规则模板
│   │   ├── session-recent-changes.py             # 跨平台 Codex SessionStart Hook
│   │   └── install_hook.py                       # Codex hooks.json 幂等合并工具
│   └── opencode/
│       ├── AGENTS.md                             # OpenCode 全局规则模板
│       └── opencode.jsonc                        # OpenCode 共享 ~/.codex/skills 配置
├── sidecars/                                     # Antigravity Sidecar 扩展插件
│   └── context-meter/                            # 上下文 Token / 缓存 / 费用与 Codex 用量监控
│       ├── README.md
│       ├── sidecar.json / package.json           # Sidecar 清单
│       ├── main.mjs / codex_usage.mjs / index.html  # Antigravity 辅助侧栏 Web UI 后端与前端
│       ├── overlay.py / overlay_core.py / codex_usage.py / win_dock.py  # 可选 PySide6 悬浮胶囊
│       ├── Start-Context-Overlay.vbs             # Windows 无黑框启动悬浮胶囊快捷脚本
│       └── install_sidecar.py                    # 跨平台 Sidecar 安装与 config.json 启用工具
└── skills/
    ├── mineru/                                   # 文档解析与 OCR
    ├── knowledge-base/                           # 跨领域联邦知识库底座 + lint_kb.py
    ├── kb-engineering/                           # 工程消费端与 Spec-First 闭环
    ├── subagent-ops/                             # 多智能体协作与 Worktree 流水线
    └── anti-drift-harness/                       # L1/L2/L3 防漂移门禁 + 硬护栏 + session_sync.py
        ├── SKILL.md
        ├── references/                           # 设计复盘、Schema、锚点契约、防顺从与大范式组合门禁
        ├── scripts/                              # drift_guard.py / guardrails.py / session_sync.py / experiment_gate.py / relay_handoff.py / install_hooks.py / 单测
        └── templates/DRIFT_GUARD.example.json
```

---

## 快速安装与新主机一键 Bootstrap

默认无参运行仅将 `skills/` 下的 5 个核心技能同步至 `~/.codex/skills/`（**不覆盖其他自定义技能，也不改动已有全局规则**）；在新主机上传入 `-Bootstrap` / `--bootstrap` 即可一键铺齐「技能 + Antigravity 三组全局 Hook + Codex 跨会话 Hook + 三端全局规则 + Antigravity Context Meter Sidecar」。

### Windows (PowerShell)

```powershell
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework

# 新主机一键完整搭建（Skills + Antigravity Hooks + Codex Hook + 三端全局规则 + Context Meter Sidecar）
.\install.ps1 -Bootstrap

# 或仅同步 Skills（默认向后兼容行为）
.\install.ps1
```

### macOS / Linux (Bash)

```bash
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework

# 新主机一键完整搭建
./install.sh --bootstrap

# 或仅同步 Skills
./install.sh
```

### 按需分项安装与安全覆盖规则

| Windows 参数 | macOS / Linux 参数 | 作用 |
| :--- | :--- | :--- |
| `-Bootstrap` | `--bootstrap` | 等价同时开启 `-WithHooks`、`-WithRules`、`-WithCodexHook`、`-WithOpenCode`、`-WithSidecars` |
| `-WithHooks` | `--with-hooks` | 调用 `install_hooks.py install`，幂等安装 Antigravity 的 `drift_guard.py`、`guardrails.py`、`session_sync.py` 至 `~/.gemini/config/` |
| `-WithRules` | `--with-rules` | 安装 `GEMINI.md` 至 `~/.gemini/config/` 与 `AGENTS.md` 至 `~/.codex/` |
| `-WithCodexHook` | `--with-codex-hook` | 安装 `session-recent-changes.py` 并幂等合并注册到 `~/.codex/hooks.json` |
| `-WithOpenCode` | `--with-opencode` | 安装 `AGENTS.md` 与 `opencode.jsonc` 至 `~/.config/opencode/` |
| `-WithSidecars` | `--with-sidecars` | 安装 `context-meter` Sidecar 至 `~/.gemini/config/sidecars/context-meter/`，自动解析本机 `node` 并在 `config.json` 中幂等启用 |
| `-ForceRules` | `--force-rules` | 若目标规则文件已存在，先备份为 `.bak` 再覆盖（未传入时默认跳过保留本地规则） |
| `-Target <dir>` | `--target <dir>` | 自定义 Skills 同步目录（默认 `~/.codex/skills`） |

> **模型名提示**：全局规则模板与 `subagent-ops` 中默认示例模型为 `gpt-6.3-astra`（编码 `medium` / 重型只读审查 `high`），新主机请按当前账号与 `~/.codex/config.toml` 实际可用模型替换。

### 后续拉取更新

```bash
git pull
# Windows（刷新 Skills、Hooks 与 Sidecar，保留已有自定义规则）:
.\install.ps1 -WithHooks -WithCodexHook -WithSidecars
# macOS / Linux:
./install.sh --with-hooks --with-codex-hook --with-sidecars
```

---

## 推荐环境依赖

| 工具 | 关联组件 | 用途 | 安装参考 |
| :--- | :--- | :--- | :--- |
| **ripgrep (`rg`)** | `knowledge-base` / `kb-engineering` | 知识库高频精准检索（替代裸 `git grep`） | Windows: `winget install --id BurntSushi.ripgrep.MSVC --exact`<br>macOS: `brew install ripgrep` |
| **Python 3.10+** | `anti-drift-harness` / `knowledge-base` / `mineru` / `configs` / `sidecars` | 运行 Hook 脚本、`lint_kb.py` 与 Bootstrap 合并逻辑（零第三方依赖） | Python 3.10+ |
| **Node.js 18+** | `sidecars/context-meter` | 运行 Antigravity Context Meter Sidecar 后端（零外部 npm 依赖） | Node.js 18+ |
| **`PySide6`（可选）** | `sidecars/context-meter` | 运行桌面悬浮胶囊 `overlay.py`（仅用 Antigravity 侧栏 Web UI 无需安装） | `pip install PySide6` |
| **Git 2.30+** | `subagent-ops` / `session_sync.py` | `git worktree` 隔离开发、串行合并与跨会话状态快照 | Git 2.30+ |
| **MinerU CLI (`mineru`)** | `mineru` / `knowledge-base` | 本地或远程 PDF/OCR/多格式文档解析 | 按 MinerU 官方文档安装并确认 `mineru --version` 可用 |
| **`@tobilu/qmd`（可选）** | `knowledge-base` | 单库文献破百篇时提供本地语义 + BM25 混合检索 | 仅在知识库扩容时按需接入 |

---

## 典型使用流

### 场景 A：科研文献入库与学习查阅

1. 将原始 PDF/论文通过 `knowledge-base` 的 **Pre-Ingest 门禁** 登记至 `<domain>/kb/raw/originals/` 与 `catalog.md`（Tier 0，大文件由 `.gitignore` 隔离）。
2. 需要精读时触发 **Tier 0 → Tier 1 懒解析**，调用 `mineru` 输出纯净 Markdown 到 `raw/docs/`。
3. 派发隔离 Subagent 将多篇相关文献聚合编译进 `wiki/<topic>.md`，并运行 `python ~/.codex/skills/knowledge-base/scripts/lint_kb.py --hub KB_HUB.md <subkb-dir>` 验证一致性。
4. 日常问答走 `KB_HUB.md → index.md → wiki/ → rg 回查 raw/docs/`，确保公式与数据可逐字溯源。

### 场景 B：基于知识库的复杂工程与研究迭代

1. 叠加 `kb-engineering`：对齐项目 `baseline/` 约束，回到 `raw/docs/` 核验精确接口签名、公式与边界条件，先产出 `<domain>/kb/specs/YYYY-MM-DD-<task>.md`。
2. 启用 `subagent-ops`：在主干冻结 `.agent-ops/ARCHITECTURE_CONTRACT.md` 与 `TASK_LEDGER.json`，在独立 Worktree 中并行实现与单测，经 Gate 3 零上下文对抗审查后串行合并。
3. 运行时由 `anti-drift-harness`（`guardrails.py` + `drift_guard.py` + `session_sync.py` + L2 实验账本 / 大范式组合门禁）守住防漂移底线，并将踩坑结论反哺回 `wiki/` 与 `.agents/RECENT_CHANGES.md`。

---

## 验证与回传维护

```powershell
# 运行防漂移、硬护栏与安装器单测
python -X utf8 .\skills\anti-drift-harness\scripts\test_drift_guard.py
python -X utf8 .\skills\anti-drift-harness\scripts\test_guardrails.py
python -X utf8 .\skills\anti-drift-harness\scripts\test_install_hooks.py

# 验证 Context Meter Sidecar 语法
node --check .\sidecars\context-meter\main.mjs
node --check .\sidecars\context-meter\codex_usage.mjs
python -m py_compile .\sidecars\context-meter\install_sidecar.py .\sidecars\context-meter\overlay.py .\sidecars\context-meter\overlay_core.py .\sidecars\context-meter\codex_usage.py .\sidecars\context-meter\win_dock.py
```

在本机迭代了全局技能或 Hook 后，可同步回仓库并提交推送（注意剔除本地测试临时目录与 `.agents/`）：

```powershell
foreach ($s in @("knowledge-base", "kb-engineering", "mineru", "subagent-ops", "anti-drift-harness")) {
    Remove-Item -Recurse -Force ".\skills\$s"
    Copy-Item -Recurse -Force "$env:USERPROFILE\.codex\skills\$s" ".\skills\$s"
}
Copy-Item -Force "$env:USERPROFILE\.gemini\config\hooks\session_sync.py" ".\skills\anti-drift-harness\scripts\session_sync.py"
git status
```

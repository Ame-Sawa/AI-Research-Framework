# AI-Research-Framework

面向个人科研、文献沉淀与工程落地的跨设备全局 Agent Skills 套件（适配 **Codex**、**Antigravity** 与 **OpenCode** 桌面端 / CLI）。

本仓库将六套正交技能整合为从**原始资料解析 → 联邦知识库编译 → 规格驱动工程设计 → 多智能体并行交付 + 运行时防漂移护栏与云端算力运维**的完整闭环，用于在多台设备之间统一分发与同步工作流规范。

---

## 整体架构

```mermaid
flowchart LR
    A["原始文献 / 文档<br/>PDF · 图片 · HTML · Office"] -->|"1. 解析 & OCR"| B["mineru<br/>高保真 Markdown + 定位符"]
    B -->|"2. Tier 0/1 入库 & 编译"| C["knowledge-base<br/>KB_HUB · wiki/ · 只读 raw/"]
    C -->|"3. 对齐 baseline & 核验原文"| D["kb-engineering<br/>可执行 specs/ 规格书"]
    D -->|"4. 契约冻结 & Worktree 并行"| E["subagent-ops<br/>多智能体开发 · 审查 · 合并"]
    E -.->|"工程踩坑 & 决策反哺"| C
    F["anti-drift-harness<br/>L1 Hook 熔断 · L2 实验平台期锁 · L3 零上下文审查"] -.->|"运行时防漂移护栏"| D
    F -.->|"阻断超长会话失忆与打地鼠"| E
```

| 层级 | 技能 | 核心职责 | 触发时机 |
| :--- | :--- | :--- | :--- |
| **文档解析层** | [`mineru`](skills/mineru/SKILL.md) | 本地 / Colab 文档解析、OCR、表格与公式提取、分页续读与稳定 `doc:...` 定位符引用 | 阅读、转换、检索或引用 PDF / 扫描件 / Office / HTML 等非纯文本文档 |
| **知识底座层** | [`knowledge-base`](skills/knowledge-base/SKILL.md) | 跨领域联邦知识库全生命周期管理（`KB_HUB.md`、Pre-Ingest 门禁、Tier 0/1 懒解析、`wiki/` 专题编译、`rg` / `qmd` 检索、`lint_kb.py` 巡检） | 初始化知识库、批量迁入文献、懒解析编译、跨学科查资料与一致性巡检 |
| **工程消费层** | [`kb-engineering`](skills/kb-engineering/SKILL.md) | 叠加在 `knowledge-base` 之上：对齐 `baseline/` 约束、强制回查 `raw/docs/` 原文核验精确规格、先出 `specs/` 规格书再编码并反哺 `wiki/` | 技术选型、架构设计、模块开发、协议/公式边界核对与排障 |
| **协作交付层** | [`subagent-ops`](skills/subagent-ops/SKILL.md) | 跨 Codex、Antigravity 与 OpenCode 共享的多智能体工程流水线：`.agent-ops/` 唯一事实源、原子锁、`git worktree` / OpenCode 原生 Worktree 隔离开发、零上下文对抗审查与串行合并 | 初始化协作目录、拆解并行任务、冻结接口契约、多智能体并行开发与审查合并 |
| **防漂移护栏层** | [`anti-drift-harness`](skills/anti-drift-harness/SKILL.md) | 面向超长会话与算法/工程迭代的三层防漂移门禁与确定性硬护栏：全局 L1 Hook（锚点防失忆脉冲、跨接力链打地鼠熔断、慢跑提醒）、确定性硬护栏（`guardrails.py` 含 `manage_task(status)` 忙等轮询熔断、L0 门禁、裸跑 `scratch/*.py` 拦截与关键门禁保护）、项目级 L2 实验账本平台期锁（Bootstrap 95% CI、防换名洗白）与 L3 零上下文盲审 / `220k` 自动接力与战略审计 | 新机器一键部署/卸载/巡检防漂移与确定性硬护栏 Hook、接入 L2 实验平台期门禁、编写锚点文档、执行防顺从匿名盲审与自治探索防空转核验 |
| **云端算力运维层** | [`cloud-gpu-ops`](skills/cloud-gpu-ops/SKILL.md) | 云端多卡 GPU 训练实例与 SSH 远程长任务的固定心跳、启动验活与看门狗等待分离（挂完 `schedule` 后零工具调用结束 turn）、PowerShell→SSH 引号契约与零闲置止损纪律 | 操作远程 SSH 服务器、租用云端 GPU 实例启动/巡检训练任务与止损回收 |

---

## 仓库目录结构

```text
AI-Research-Framework/
├── README.md
├── install.ps1                                 # Windows 一键安装 / 同步脚本
├── install.sh                                  # macOS / Linux 一键安装 / 同步脚本
└── skills/
    ├── mineru/                                 # 文档解析与 OCR
    │   ├── SKILL.md
    │   ├── references/colab.md                 # Google Colab 远程解析指南
    │   └── scripts/colab/
    │       ├── parse-colab.ps1
    │       └── parse_remote.py
    ├── knowledge-base/                         # 跨领域联邦知识库底座
    │   ├── SKILL.md
    │   ├── references/workflows-detail.md      # Init / Pre-Ingest / 编译 / Lint 细则
    │   └── scripts/lint_kb.py                  # 知识库结构与状态机巡检脚本
    ├── kb-engineering/                         # 工程消费端与 Spec-First 闭环
    │   └── SKILL.md
    ├── subagent-ops/                           # 多智能体协作与 Worktree 流水线
    │   └── SKILL.md
    ├── anti-drift-harness/                     # 三层自动化防漂移门禁 + 确定性硬护栏（L1 Hook + L2 实验锁 + L3 接力/盲审）
    │   ├── SKILL.md
    │   ├── references/                         # 设计复盘、Schema 契约、锚点文档契约、防顺从盲审与自治探索闸门
    │   ├── scripts/                            # drift_guard.py / guardrails.py / experiment_gate.py / relay_handoff.py / install_hooks.py / 单测
    │   └── templates/DRIFT_GUARD.example.json
    └── cloud-gpu-ops/                          # 云端 GPU 训练实例与 SSH 长任务看门狗/止损纪律
        └── SKILL.md
```

---

## 快速安装与跨设备同步

安装脚本默认将 `skills/` 下的 6 个技能同步至 `~/.codex/skills/`，**仅覆盖更新本仓库包含的技能目录**，不会影响目标目录中已有的其他自定义技能。

### Windows (PowerShell)

```powershell
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework
.\install.ps1
```

如需同步到其他目录（例如 `~/.gemini/antigravity/skills` 或 `~/.config/opencode/skills`）：

```powershell
.\install.ps1 -Target "$env:USERPROFILE\.gemini\antigravity\skills"
```

> **OpenCode 用户快捷方式**：也可以无需重复拷贝，直接在全局 `~/.config/opencode/opencode.jsonc` 中添加 `"skills": ["~/.codex/skills"]` 共享同一份技能目录。

### macOS / Linux (Bash)

```bash
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework
./install.sh
```

如需同步到其他目录：

```bash
./install.sh --target "$HOME/.gemini/antigravity/skills"
```

### 后续拉取更新

在其他设备上同步最新版本只需两步：

```bash
git pull
# Windows:
.\install.ps1
# macOS / Linux:
./install.sh
```

---

## 推荐环境依赖

部分技能脚本与工作流依赖以下本机命令行工具（按需安装）：

| 工具 | 关联技能 | 用途 | 安装参考 |
| :--- | :--- | :--- | :--- |
| **ripgrep (`rg`)** | `knowledge-base` / `kb-engineering` | 知识库高频精准检索（替代裸 `git grep`） | Windows: `winget install --id BurntSushi.ripgrep.MSVC --exact`<br>macOS: `brew install ripgrep` |
| **MinerU CLI (`mineru`)** | `mineru` / `knowledge-base` | 本地或远程 PDF/OCR/多格式文档解析 | 按 MinerU 官方文档安装并确认 `mineru --version` 可用 |
| **Python 3** | `knowledge-base` / `mineru` / `anti-drift-harness` | 运行 `lint_kb.py` 巡检、Colab 辅助脚本与防漂移 Hook/门禁脚本 | Python 3.10+ |
| **Git** | `subagent-ops` | `git worktree` 隔离开发与串行合并门禁 | Git 2.30+ |
| **`@tobilu/qmd`（可选）** | `knowledge-base` | 单库文献破百篇时提供本地语义 + BM25 混合检索 | 仅在知识库扩容时按需接入 |

---

## 典型使用流

### 场景 A：科研文献入库与学习查阅

1. 将原始 PDF/论文通过 `knowledge-base` 的 **Pre-Ingest 门禁** 登记至 `<domain>/kb/raw/originals/` 与 `catalog.md`（Tier 0，大文件由 `.gitignore` 隔离）。
2. 需要精读时触发 **Tier 0 → Tier 1 懒解析**，调用 `mineru` 输出纯净 Markdown 到 `raw/docs/`。
3. 派发隔离 Subagent 将多篇相关文献聚合编译进 `wiki/<topic>.md`，并运行 `python ~/.codex/skills/knowledge-base/scripts/lint_kb.py --hub KB_HUB.md <subkb-dir>` 验证一致性。
4. 日常问答走 `KB_HUB.md → index.md → wiki/ → rg 回查 raw/docs/`，确保公式与数据可逐字溯源。

### 场景 B：基于知识库的复杂工程开发

1. 叠加 `kb-engineering`：对齐项目 `baseline/` 约束，回到 `raw/docs/` 核验精确接口签名、公式与边界条件，先产出 `<domain>/kb/specs/YYYY-MM-DD-<task>.md`。
2. 启用 `subagent-ops`：在主干冻结 `.agent-ops/ARCHITECTURE_CONTRACT.md` 与 `TASK_LEDGER.json`，在独立 `git worktree` 中并行实现与单测，经零上下文对抗审查后串行合并。
3. 将实施过程中发现的隐蔽陷阱或架构决策反哺回 `wiki/` 并刷新 `Last Verified`。

---

## 维护与回传

在本机调整了 `~/.codex/skills/` 下的技能后，可复制回本仓库的 `skills/` 目录并提交推送，便于其他设备拉取同步：

```powershell
# 示例（Windows PowerShell）
foreach ($s in @("knowledge-base", "kb-engineering", "mineru", "subagent-ops", "anti-drift-harness", "cloud-gpu-ops")) {
    Remove-Item -Recurse -Force ".\skills\$s"
    Copy-Item -Recurse -Force "$env:USERPROFILE\.codex\skills\$s" ".\skills\$s"
}
git status
```

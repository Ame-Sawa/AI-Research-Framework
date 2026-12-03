# AI-Research-Framework

跨设备分发的全局 Agent Skills 集合，面向科研文献管理、知识库构建、文档解析与多智能体工程协作。

## 包含技能

| 技能 | 目录 | 说明 |
| :--- | :--- | :--- |
| **knowledge-base** | `skills/knowledge-base/` | 跨领域联邦知识库底座：初始化、预处理迁入、Tier 0/1 懒解析、wiki 编译、三段式查阅与一致性巡检（含 `scripts/lint_kb.py`） |
| **kb-engineering** | `skills/kb-engineering/` | 工程消费端叠加技能：对齐 baseline 约束、回查 `raw/docs` 原文、生成 `specs/` 规格书并反哺 `wiki/` |
| **mineru** | `skills/mineru/` | 文档解析与 OCR 首选工具（PDF、扫描图、Office、HTML、EPUB 等），支持长文档、公式、表格与 Colab 远程解析 |
| **subagent-ops** | `skills/subagent-ops/` | 多智能体工程协作流水线：协作目录初始化、任务拆解、契约冻结、git worktree 并行开发与审查合并门禁 |

## 快速安装 / 更新到本机

默认安装至 `~/.codex/skills/`（仅更新本仓库包含的技能目录，不删除目标目录中的其他技能）。

### Windows (PowerShell)

```powershell
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework
.\install.ps1
```

如需指定其他目标目录（例如 `~/.gemini/antigravity/skills`）：

```powershell
.\install.ps1 -Target "$env:USERPROFILE\.gemini\antigravity\skills"
```

### macOS / Linux (Bash)

```bash
git clone https://github.com/Ame-Sawa/AI-Research-Framework.git
cd AI-Research-Framework
bash ./install.sh
```

如需指定其他目标目录：

```bash
bash ./install.sh --target "$HOME/.gemini/antigravity/skills"
```

### 后续更新

```bash
git pull
```

然后重新运行 `.\install.ps1` 或 `bash ./install.sh` 即可覆盖同步到最新版本。

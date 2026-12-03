# 联邦知识库低频工作流与落盘契约细则

> 本文件由 `knowledge-base/SKILL.md` 按需引用，仅在执行 **Init / Pre-Ingest / MinerU 懒解析 / 批量编译 / Lint** 时按需读取，避免污染日常 `Query` 的主会话上下文。

---

## 1. 初始化细则（Init）

1. **顶层路由**：若仓库尚无 `KB_HUB.md`，在根目录创建并登记首批物理子库（按学科唯一归属）与场景视角路由表（多对多映射）；在根目录 `AGENTS.md` 追加 ≤ 5 行极简路由声明。
2. **Git 大文件隔离（必检）**：初始化首个子库时，检查仓库根目录 `.gitignore`，确保已隔离 `**/kb/raw/originals/` 下的二进制大文件（`*.pdf`、`*.epub`、`*.pptx`、`*.docx`、`*.mp4`、`*.mkv`、`*.zip`、`*.7z`），避免 `.git` 对象库膨胀与 `git worktree` 变慢；仅将轻量的 `catalog.md`、`index.md`、`wiki/`、`raw/docs/`、`log.md` 纳入 Git 版本控制。
3. **子库目录树**：创建 `<domain>/kb/` 下的 `wiki/`、`raw/docs/`、`raw/originals/`（按需建 `baseline/`、`specs/`、`catalog.md`），生成 `index.md`（含「待编译队列：`parsed` 未编译数」状态栏）与 `log.md` 首条 `init` 记录。
4. **子库分裂时机**：单一子库内某个子方向精读文献 < 30–50 篇时先合在大域子库下作 `wiki/` 专题；突破 ~50 篇再独立拆分为新子库并在 `KB_HUB.md` 新增一行。

---

## 2. 存量迁入预处理门禁（Pre-Ingest Gate）

严禁把历史目录里的 PDF/Markdown 粗暴挪入 `raw/originals/`。迁移前必须逐项通过四步门禁：

1. **去重与完整性核验**：校验文件非空与魔数头（如 PDF 为 `%PDF-`），合并/清理跨目录重复副本。
2. **全仓引用扫描**：优先用 `rg`（缺失时用 PowerShell `Select-String` 或 `git grep --untracked`；**严禁裸 `git grep`**）扫描现有 README、笔记与闪卡是否硬编码引用了旧路径，列出并同步更新受影响链接。
3. **命名与元数据标准化**：统一补充年份、作者/来源、主题标签与一句话定位。
4. **Tier 0 台账登记**：将原件迁入 `raw/originals/`（保留清晰的子目录分类），在 `catalog.md` 中全部登记为 `archived`，并在 `log.md` 追加 `## [YYYY-MM-DD] pre-ingest | <批次简述>`。**不强行一次性全量解析**。

---

## 3. MinerU 懒解析产物落盘契约（Tier 0 → Tier 1）

调用 `mineru` Skill 将 `raw/originals/` 中的 PDF/Office 转为纯净 Markdown 写入 `raw/docs/` 时，严格遵守以下目录与清理契约：

1. **纯净文本优先**：单篇解析产物主文件落盘为 `raw/docs/<doc-slug>.md`（命名与 `catalog.md` 对应清晰）。
2. **插图与多媒体资产**：
   - 若解析包含必要图表/公式截图，统一放入 `raw/docs/assets/<doc-slug>/`（或 `<doc-slug>/images/`），确保 Markdown 内图片引用为**相对当前 `.md` 的有效相对路径**；
   - 严禁把 MinerU 自动生成的临时中间文件（如 `content_list.json`、`middle.json`、`*_layout.pdf`、`*_spans.pdf`）遗留在 `raw/docs/` 中，解析确认无误后清理中间产物，只保留 `.md` 与被引用的图片。
3. **状态同步**：解析完成后，立即更新 `catalog.md` 对应行的状态为 `parsed` 并填入 `raw/docs/` 相对路径，同时更新 `index.md` 的「待编译队列（`parsed` 未编译数）」。

---

## 4. `wiki/` 专题页骨架、防过期元数据与编译护栏

### 4.1 专题页统一骨架（元数据头 + 4 必选 + 2 可选）

每个 `wiki/<topic>.md` 顶部必须附带 2 行极简时效元数据（防止高频演进学科在无新文献冲突时自然过期）：

```markdown
> **Last Verified**: YYYY-MM-DD | **Scope/Version**: <适用版本/前提，如 URP 14.0 / MinerU 4.x / 通用认知机制>
```

正文采用 **4 必选 + 2 可选** 结构（**路径契约**：`wiki/` 内所有 Markdown 链接一律使用**相对当前文件的路径**，如 `../raw/docs/<文件名>.md`；对话回复引用时使用**项目根相对路径**）：
1. **问题定义与直觉**（必选）
2. **核心机制、公式与反直觉陷阱**（必选）
3. **多文献演进、方案权衡与冲突记录**（必选；保留历史，旧结论用 `> **Status: Outdated** (YYYY-MM-DD)` 或 `> **Status: Disputed**` 标注）
4. **原文精确指路表（Source Pointers）**（必选：`../raw/docs/<文件名>.md` + 章节/小节标题 + 推荐 `rg` 关键词）
5. **工程决策与未决问题**（可选 · 结合 `baseline/`）
6. **学习误区与练习/闪卡锚点**（可选 · 关联 `flashcards/`）

### 4.2 编译前规划、隔离反灌水与膨胀告警
1. **编译前水位门禁**：先规划正交专题划分（每子库 5–12 个专题），批量编译（≥ 3 篇）前向用户汇报专题划分表；若**子库专题总数将 > 12 篇**（提示拆分子库）或**单专题挂靠文献 > 8–10 篇**（提示拆分专题），必须先提醒用户确认。
2. **隔离编译与反灌水提示**：按专题派发隔离 Subagent 深读 `raw/docs/*.md`，提示词中必须显式声明：“**允许并鼓励对无增量文献输出 `No material`，严禁为凑产出复述已有结论或大段照搬原文**”。
3. **编译后回执与膨胀告警**：更新 `index.md`（同步清零/扣减 `parsed` 待编译数）与 `catalog.md`（标 `compiled` 或 `no-material`，后者在 `log.md` 写固定行 `- Disposition: No material`），向用户输出极简回执（逐篇处置态 `New / Update / Disputed / No material` + 各专题页当前行数）。若任意单个 `wiki/<topic>.md` 超过 **300 行或 ~32 KB**，主动弹出膨胀预警。启用 `qmd` 的子库依次执行 `qmd update` → `qmd embed`，并在 `log.md` 追加 `## [YYYY-MM-DD] ingest | <简述>`。

---

## 5. 巡检三级权限（Lint）

机械扫描**优先直接运行确定性脚本**（无需将脚本源码读入上下文）：
```bash
python <skill-dir>/scripts/lint_kb.py --hub KB_HUB.md <subkb-dir> [<subkb-dir> ...]
```

- **Safe Fixes（自动修）**：补漏 `index.md`/`catalog.md` 条目、修复唯一匹配的相对路径、删除死掉的 `See Also` 链接（`index.md` 指向不存在文件时仅标 `[MISSING]`，禁止自动删行）。
- **Mechanical Reports（只报不修）**：由 `lint_kb.py` 校验 `KB_HUB.md` 顶层注册路径与跨学科桥接链接、子库必需结构、精确文件名边界孤儿扫描、`catalog.md` 状态机因果一致性（`parsed`/`compiled` 与 `raw/docs/`、`wiki/` 的对应关系）、禁止 `wiki/` 子目录嵌套、URL 解码断链校验及 >300 行（或 ~32 KB）膨胀预警。
- **Judgment Reports（交人工裁决）**：跨页或跨子库矛盾、缺失状态块、超过半年的高频演进领域 `Last Verified` 过期预警与过时归档，汇总报告并在 `log.md` 追加 `## [YYYY-MM-DD] lint | <巡检范围与结论>`。

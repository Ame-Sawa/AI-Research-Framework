---
name: knowledge-base
description: 初始化、预处理迁入、按需懒解析、编译、查阅和巡检跨领域联邦知识库。用于维护根目录 KB_HUB.md 与各学科子库（<domain>/kb/）、执行存量资料预处理门禁、Tier 0/1 懒解析与 wiki/ 编译、三段式查阅与 qmd 四路混合检索，以及一致性巡检。
---

# 联邦知识库通用底座（Knowledge Base）

本技能基于 Karpathy LLM Wiki 知识编译范式，面向跨学科个人学习与工程项目共用的知识库底座。核心定位：`KB_HUB.md` 是跨领域顶层路由，`wiki/` 是高密度专题导航、演进对比与反直觉避坑账本，`raw/` 原文是核对精确规格、公式、推导、协议字段与参数的唯一事实来源（SSoT）。

> 职责边界：本技能负责**全生命周期知识库维护与通用查阅**。涉及代码实现、架构选型、排障或 `specs/` 产出时叠加使用 `kb-engineering`；教学与制卡直接消费同一底座。
> **按需加载**：`Init / Pre-Ingest / MinerU 落盘契约 / 批量编译细则 / Lint 权限` 见 [references/workflows-detail.md](references/workflows-detail.md)，**仅在执行对应维护任务时读取**，日常 `Query` 无需加载。

## 七条核心纪律

1. **`raw/` 与 `baseline/` 绝对只读，大文件隔离 Git**：严禁修改、重排或删除已入库的 `raw/` 与 `baseline/` 文件；新版本与勘误以新路径写入 `raw/`。仓库 `.gitignore` 必须忽略 `**/kb/raw/originals/` 下的二进制大文件（如 `*.pdf`），避免 `.git` 与 `git worktree` 膨胀。
2. **禁止仅凭 `wiki/` 摘要下精确结论（溯源不变量）**：凡涉及公式推导、实验数据、协议/API 字段、边界阈值或直接引语，必须顺着指路表回到 `raw/docs/` 用 `rg` + 带行范围 `read` 核实原始段落并照录；定位不到则放弃精确值。
3. **高信噪比准入 + 拒绝一文一笔记**：按主题/问题域将多份文献聚合编译进 `wiki/<topic>.md`（顶部附 `Last Verified` 与 `Scope/Version` 防自然过期）。无增量来源标记 `no-material`，保留 `raw/` 并在 `log.md` 留痕。
4. **反过度设计三禁令**：禁止源文件 SHA-256 哈希校验；禁止持久化精确行号锚点（只写 `raw/docs/<文件名>.md` + 章节标题与 `rg` 关键词）；禁止编造无校准数值置信度打分。
5. **上下文水位保护（防 Context Rot）**：
   - 严禁在主会话全量 `read` 多篇长原文，**且 `catalog.md` 超过 ~50 行时严禁全量 `read_file`**（必须先 `rg` 检索再局部读取）；
   - 单次编译 ≥ 2 份长文档或跨 ≥ 3 份文献综合调研，必须派发隔离 Subagent 消化原文并将产物落盘，仅回传路径与 ≤ 10 行摘要；共享导航文件（`index.md`、`catalog.md`、`log.md`、`KB_HUB.md`）由主控串行更新。
6. **存量迁移必过 Pre-Ingest 门禁**：严禁直接把历史目录 PDF/MD 粗暴挪入 `raw/originals/`；必须按 [workflows-detail.md §2](references/workflows-detail.md) 完成去重校验、全仓引用扫描、命名标准化与 Tier 0 `catalog.md` 登记。
7. **检索工具前置保障、规模边界与四路分工**：
   - **强制优先 `rg`（缺则主动安装）**：首次检索若检测不到 `rg`，**主动帮用户安装 `ripgrep`**（Windows: `winget install --id BurntSushi.ripgrep.MSVC --exact --silent`；macOS: `brew install ripgrep`；Linux: `apt/pacman install ripgrep`）；仅在无权限或安装失败时临时回退 PowerShell `Select-String` 或 `git grep --untracked`（**严禁使用裸 `git grep`**，否则所有未 `git add` 的新文件会被静默漏检！）。
   - **默认模式（单库精读 ≤ ~100 篇）**：走 `KB_HUB.md → index.md → rg`；严禁自建 Python/ChromaDB RAG 脚本。
   - **扩容模式（破百篇或换词漏检）**：接入端侧 `@tobilu/qmd`（按学科建 collection，**仅索引 `wiki/` 与 `raw/docs/`，排除 `raw/originals/`、`specs/`、`eval/`**；中文/双语切至 `Qwen3-Embedding-0.6B-Q8_0` 并 `qmd embed -f`；Windows 设 `QMD_EMBED_PARALLELISM=1`）。
   - **四路分工**：① 精确术语/公式/作者 → `rg` 与 `index.md`；② 模糊换词回忆 → `qmd query`（传复数 `collections`，跨集合调大 `-n`）；③ 概念演进与关联 → `wiki/` 内链；④ hybrid 偏弱时**必补纯 BM25（`qmd search`）**；检索片段绝不直接当事实，必须 `read` 原文核实。

## 目录结构

- **根目录 `KB_HUB.md`**（≤ 80 行）：全仓唯一顶层路由（物理子库注册表、场景视角映射、`docs/cross-domain/` 与检索基线）。
- **单学科子库 `<domain>/kb/`**（现有单库可沿用 `docs/kb/`）：
  `index.md`（≤ 80 行，含 `wiki/` 路由表与 `parsed` 待编译队列计数）、`catalog.md`（Tier 0/1 总台账，破 ~50 篇或批量 PDF 时启用）、`log.md`（只追加流水账）、`wiki/`（严格一级，禁止嵌套）、`raw/originals/`（Tier 0 只读原件）、`raw/docs/`（Tier 1 MinerU 纯净 Markdown + `assets/`）、按需建 `baseline/`、`specs/`、`eval/`。

## 高频操作流

### 1. 通用查阅与核验（Query）
1. **并行定域与握全局**：读 `KB_HUB.md` 锁定 1–2 个目标子库（已知目标子库时**单轮并行读取** `KB_HUB.md` 与 `<subkb>/index.md` 降延迟；跨领域一并查 `docs/cross-domain/`）。若 `index.md` 显示 `parsed` 待编译数 > 0，顺手检索 `catalog.md` 的 `parsed` 行，防止漏掉未编译文献。
2. **定位专题或触发 Tier 0 懒解析**：
   - 命中 `wiki/<topic>.md` → 读专题掌握脉络、陷阱、时效（`Last Verified`）与指路表；
   - **Tier 0 懒触发协议**：若 `wiki/` 与 `raw/docs/` 均未命中，但检索 `catalog.md` 命中 `archived` 原件，**必须先向用户汇报命中篇目，询问是否现场调用 `mineru` 执行 Tier 0 → Tier 1 懒解析**，确认后再基于原文作答（绝不绕过库内已有文献凭空编造）。
3. **回查原文核细节**：按指路表对 `raw/docs/<文件名>.md` 用 `rg` + 带行范围 `read`（上下 60–120 行）逐字核实；关键图表按需用 `mineru read <定位符> --format image` 核验。
4. **分级留痕（消除写放大与并发冲突）**：
   - **普通单次只读问答**：免写 `log.md`；
   - **高价值/变更型查询**（产出 `specs/`、反哺更新 `wiki/`、或跨 ≥ 3 篇深度调研）：在子库 `log.md` 追加：
     ```text
     ## [YYYY-MM-DD] query | <问题简述>
     - Pages read: KB_HUB.md, <subkb>/index.md, wiki/xx.md, raw/docs/yy.md
     - Cited in answer: wiki/xx.md, raw/docs/yy.md (§X.Y)
     - Filed back: updated wiki/xx.md (或 specs/xxx.md / none)
     ```

### 2. 初始化 / 预处理迁入 / 懒解析与编译 / 巡检
执行 **Init、Pre-Ingest、Tier 0→1 MinerU 解析、分治编译进 `wiki/` 或 Lint 巡检** 时，先按需读取 [references/workflows-detail.md](references/workflows-detail.md) 执行完整门禁与护栏；机械巡检直接运行：
```bash
python <skill-dir>/scripts/lint_kb.py --hub KB_HUB.md <subkb-dir> [<subkb-dir> ...]
```

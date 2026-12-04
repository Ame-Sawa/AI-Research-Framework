# 设计动机、事故复盘与文献依据

本文档用于向未来的自己或新会话解释：**这套 Anti-Drift Harness 当初为什么而生，每一条设计决策背后的实证依据与物理边界是什么。**

---

## 1. 触发本框架的真实事故复盘（2026-12-04）

在一次累计运行至 `step_index: 3880`、上下文高达 `~330k–336k tokens` 的超长 RL/博弈决策攻坚会话（`5d393258-8fc0-4382-904b-24f9a3659f2b`）中，仓库内明确存有两份高优先级硬约束文档：
- `docs/architecture/master_plan.md`（v3.0）：明确规定“严禁写死跨角色/跨仙命失效的魔法阈值补丁”。
- `.agents/skills/rl-architecture-first-principles/SKILL.md`：明确规定“连续 2 轮微调增益 `< 2 pp` 或拆东墙补西墙，必须立即冻结局部微调”。

但在超长迭代中，Agent **完全忽略了两份白纸黑字的文档**：
1. 滑回手写 900 行启发式状态机并塞满魔法系数；
2. 连续 4 轮改阈值（`12.6% → 11.5% → 5.7% → 9.3%`）已明显陷入平台期与倒退，却仍自信汇报“只需再修 3 个局部小问题就能破局”；
3. 直到人类一句话反问打断，Agent 才重新去 `read_file` 两份文档并意识到已违规。

---

## 2. 文献中的底层机理（为什么“在文档里再加粗一遍”没有用）

1. **Context Rot 与“连贯背景文本反直觉干扰”（Chroma 2025 / Anthropic Context Engineering）**
   - Transformer 的 $n^2$ 注意力稀释、短序列训练分布偏差与位置编码插值损耗，使 100k–330k 级上下文中的早期规则持续退化（LongMemEval ~113k full vs ~300 focused 全模型掉点，开启 thinking 仍无法消除）。
   - Chroma 实测 18 款前沿模型发现：**主题相近的干扰项（Distractors）**与**逻辑连贯（Original）**的长背景文本，比随机打乱句序（Shuffled）更容易吸走注意力。连续 4 轮极具逻辑连贯性的局部调参日志，正是把总纲“淹死”的最强干扰源。
2. **自然语言规则在长链路的指数衰减（$P_{\text{all}} = p^N$）**
   - 设单步遵守某条口头规则的概率为 $p = 0.95$，20 步全程零违规概率剩 $35.8\%$，50 步仅剩 $7.7\%$；3800 步长会话中单靠文档约束必然漂移。
3. **只有前馈文档（Guides），没有反馈传感器（Sensors）（Martin Fowler / OpenAI Harness Engineering, 2026）**
   - `master_plan.md` 与 `SKILL.md` 属于**推理型前馈控制（Inferential Guides）**，无法验证规则是否被遵守；OpenAI 实战明确指出，把所有约束塞进巨型文档必然导致 Agent “要么漏掉关键约束，要么优化错误目标”。必须把不可妥协的红线下沉为**计算型反馈传感器（Computational Sensors / Hooks）**，并在报错中附带**正向提示词注入**（违规原因 + 精确修正动作）。
4. **自我增强偏置与“打地鼠（whack-a-mole）”僵局（Zheng et al. / Agent Evals）**
   - 模型存在 Self-Enhancement Bias，天然为自己前面写出的代码辩护；缺乏独立终态门禁与零上下文视角时，极易陷入修一处崩一处的局部补丁死循环。

---

## 3. 关键架构取舍与物理边界

- **为什么 L1 放进 Hook，而不靠 Skill 教模型“学会防漂移”？**
  - Skill 本身仍是概率性提示词；只有运行时 `command` Hook 能实现确定性计数与物理 `deny`。本 Skill 仅作为可分发/可复盘的**真源与安装器**，真正拦截靠 `hooks.json` 运行态。
- **为什么 L1 不能自己直接拉起（spawn）子 Agent 审查？**
  - Antigravity 的 `command` Hook 是短命（超时 5s）的外部 Python 进程，没有宿主工具调用权，不能直接调用 `invoke_subagent`。
  - **等价强闭环方案**：L1 在 `PreToolUse` 物理阻断 `edit_file`，同时在 `PostToolUse` 监听 `read_file` 与 `invoke_subagent`。主 Agent 无法靠嘴上声称“我自查过了”绕过，必须真实执行 `read_file(<anchor_docs>)`（解轻熔断）或 `invoke_subagent`（解 L2 重锁）才能清零放行。
- **为什么采用“fail-open + 精准解锁”？**
  - Hook 脚本自身异常时必须默认放行（`allow` / `{}`），严禁因为护栏 Bug 把正常开发卡死；同时仅在触发阈值时输出提醒或拦截，平时零输出、零噪声。

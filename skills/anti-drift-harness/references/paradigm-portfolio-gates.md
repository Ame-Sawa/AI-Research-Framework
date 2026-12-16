# 大范式组合治理门禁（Paradigm Portfolio Gates）

> 适用范围：跨项目通用（当项目在单一旧基座上连续遭遇 3 次以上局部机制证伪，或需要系统性探索多条正交前沿大范式时启用）。本规范解决“对抗审计员既当裁判又选方向导致长期锁死在旧基座局部补丁”的防御型守门员悖论。

---

## 1. 核心闭环（5 步状态机）

1. **1A · 前沿立项员（Divergent Proposer）**：
   - 强制结合**前沿文献检索**与项目 `DEAD_ENDS.md`，提出 **2–3 条相互正交、彻底脱离已退役旧基座**的大范式；
   - 按「预期上限 × 验证速度」排序，为每条范式写明：① 核心互斥轴（`action_space` / `valuation_signal` / `data_learning_paradigm` / `search_control_architecture`）；② 最小可用研究基座（MVP Base）设计；③ **1 行量化 `Family #1` 早停线**（什么结果算直接证伪核心假设）。
2. **1B · 红线初审员（Convergent Red-Line Auditor）**：
   - 强制与立项员**角色分离（`auditor != proposer`）**；不凭风险厌恶把大范式打回旧基座小补丁，只按 **3 条硬红线** 签发 `PASS / FAIL`：
     1. **真正交性**：各范式在至少一根核心轴上互斥，且彻底脱离 `retired_bases`；
     2. **合规红线**：不越级触碰 `PHASE_GATE` 锁定阶段、Hold-out 考场或禁用能力（如付费云 GPU）；
     3. **早停口径明确**：`Family #1` 证伪早停线量化可执行。
3. **逐范式懒建基座（Lazy MVP Base）**：
   - 默认每次只为当前最高优先级的 **1 个** 已批准范式建立**最小可用研究基座**，过基础验活（0 泄漏 / 冒烟通 / 若为网络过 2-batch 过拟合）后标记 `BASE_READY`，严禁未验证先一次性铺满多个重基座。
4. **单范式 Family 有界循环（`<= 3` 上限 + 允许 1 次早停 + 增量基座边界）**：
   - 在基座上以 `Family` 为单位走 Harness 流程：`审核 → 批预算 → （增补基座）→ 开机实验 → 扣预算`；
   - **上限为 3 个 Family（Cap，不是下限）**：
     - **`Family #1` 强制为该范式的纯粹原版 MVP（`--vanilla-mvp`）**；
     - 若 `Family #1` 直接证伪该范式核心假设（`FALSIFIED_CORE`）→ **允许 1 次即早停剪枝（`PRUNED_EARLY`）**，立即释放槽位切去建下一个范式的 MVP 基座；
     - 仅当 `Family #1` 出现生命迹象或清晰可修短板时，才在正交子方向上批 `Family #2 / #3`；
   - **增补基座硬边界**：`（增补基座）` 仅允许扩展该范式自身的算法/数据/特征模块，**物理禁止触碰冻结公共记分牌与数据隔离底座**。
5. **冻结公共记分牌横向评估（Cross-Paradigm Portfolio Review）**：
   - 所有大范式的每个 Family 最终产物必须写入**同一套冻结公共记分牌**（共享起点/隔离口径/核心指标/耗时）；
   - 横向对比各范式在统一记分牌上的潜力与性价比，决定集中算力晋升胜出范式、淘汰弱范式，或回到 1A 重新检索前沿开新范式（若某范式已提前打穿出口门禁，可直接晋升而无需铺完剩余排队范式）。

---

## 2. 确定性物理接管接口（以 REA 实现为参考）

- 账本与 CLI：`scripts/paradigm_portfolio.py`（账本 `.agents/PARADIGM_PORTFOLIO.json`）
  - `propose-paradigm` → `audit-paradigm` → `record-base-ready` → `record-base-extension` → `record-scoreboard` → `prune-paradigm` / `retire-base` / `scoreboard`
- Harness 联动：`.agents/DRIFT_GUARD.json["research_harness"]["enforce_paradigm_portfolio"] = true` 时，`research_harness.py register-family` 自动校验：
  1. 拒绝挂载已退役基座（`retired_bases`）；
  2. 强制范式已过 1B 初审且基座就绪（`BASE_READY` / `ACTIVE`）；
  3. 强制 `Family #1` 标记 `--vanilla-mvp`，且 `Family #1` 为 `FALSIFIED_CORE` 时拒绝继续开 `Family #2`；
  4. 物理封顶 `max_families = 3`。

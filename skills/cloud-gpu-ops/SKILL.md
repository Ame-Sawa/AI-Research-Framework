---
name: cloud-gpu-ops
description: 云端 GPU 训练实例（如多卡 4090/A100）与 SSH 远程长任务的启动验活、看门狗巡检、止损与零闲置纪律。仅在操作远程 SSH 服务器或租用云端 GPU 实例时按需加载。
---

# 云端 GPU 与 SSH 长任务运维纪律

1. **SSH 固定心跳与连接超时**：所有 `ssh`/`scp` 命令固定携带 `-o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=2 -n`，防止网络抖动导致挂死。
2. **启动验活与等待分离**：云端长任务严禁前台直挂 SSH 盲等结束，必须先同步完成「后台启动 + 2 秒验活」：
   ```bash
   nohup <cmd> > /tmp/run.log 2>&1 < /dev/null & pid=$!; sleep 2; ps -p $pid; head -n 20 /tmp/run.log
   ```
   当场确认进程存活且无首屏报错后再进入等待；等待阶段使用 `schedule(TimerCondition="any")` 巡检时单次间隔 **≤ 180 秒**（除非用户明确要求更长间隔），并以最近窗口新增输出/指标变化判定进展。**挂完 `schedule` 后必须零工具调用直接结束 turn 等待系统异步唤醒**，严禁继续 `manage_task(status)` 忙等轮询（底层 `hooks/guardrails.py` 亦已做 45s/2 次硬熔断）。
3. **PowerShell → SSH 引号契约**：在 Windows PowerShell 调用 `ssh` 时，远端命令一律用单引号 `'...'` 包裹或显式写死完整 `PATH`（禁止双引号内传 `$VAR`，底层 `hooks/guardrails.py` 亦已做硬拦截）。
4. **云端多卡止损与零闲置铁律**：租用的多卡云端实例（如 8×4090）**只用于满卡并行训练**；一旦停训且权重/日志拉回本地，**必须第一时间提醒用户销毁实例止费**，严禁让多卡云机空转着跑单卡评测、离线分析或任何本地 GPU 可零成本完成的任务。

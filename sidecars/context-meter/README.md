# Context Meter（Antigravity Sidecar + 桌面悬浮胶囊）

只读监控当前 Antigravity 会话与关联 Codex CLI 子任务的上下文 Token 占用、Prompt Cache 命中率、压缩事件（Compaction）、逐轮增长曲线与估算费用。

## 核心能力

- **Antigravity 辅助侧栏（Web UI）**：零第三方前端/Node 依赖，自动读取 `<appData>/brain/<conversationId>/.system_generated/logs/transcript.jsonl`，实时展示当前上下文窗口占比、缓存命中率、分模型费用与最近轮次明细。
- **Codex CLI 联合统计**：自动从当前会话记录中发现委派过的 Codex session（含子代理 rollout），汇总 Token 用量、缓存命中率、峰值上下文与运行中状态。
- **可选桌面悬浮胶囊（PySide6）**：点击侧栏按钮或运行 `overlay.py` / `Start-Context-Overlay.vbs` 启动，支持自动跟随当前会话、深浅主题自适应，以及 Windows 下自动停靠 Antigravity 标题栏（`win_dock.py`，非 Windows 自动降级为普通悬浮窗）。

## 安装

推荐通过仓库根目录一键脚本安装：

```powershell
# Windows（随 Bootstrap 一并安装，或单独安装）
.\install.ps1 -WithSidecars
```

```bash
# macOS / Linux
./install.sh --with-sidecars
```

也可以直接运行安装脚本：

```bash
python -X utf8 sidecars/context-meter/install_sidecar.py --config-dir ~/.gemini/config
```

安装完成后重启 Antigravity，即可在右侧辅助栏看到 **Context** 面板。

## 环境要求与可选环境变量

| 依赖 / 变量 | 必需 | 说明 |
| :--- | :---: | :--- |
| **Node.js 18+** | 是 | 运行 `main.mjs` Sidecar 后端（零外部 npm 依赖，复用 Antigravity 内置 `sidecar_sdk`） |
| **Python 3.10+ + `PySide6`** | 可选 | 仅用于桌面悬浮胶囊 `overlay.py`；仅用侧栏 Web UI 无需安装 |
| `CONTEXT_METER_PYTHON` | 可选 | 指定侧栏启动 `overlay.py` 及 `Start-Context-Overlay.vbs` 时使用的 Python / `pythonw` 路径 |
| `ANTIGRAVITY_SIDECAR_APP_DATA_DIR` | 可选 | 自定义 Antigravity `brain/` 所在数据目录（默认 `~/.gemini/antigravity`） |

## 快速自测

```bash
# 使用当前存在的 conversationId 验证只读解析链路
node sidecars/context-meter/main.mjs --test <conversationId>
```

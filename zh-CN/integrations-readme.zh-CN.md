> 本文译自 ViMax 仓库的 `integrations/README.md`（HKUDS/ViMax，MIT 许可）。原文：https://github.com/HKUDS/ViMax

# ViMax 与 Codex、Claude Code 集成

在 Linux 或 macOS 上，用 Python 3.12 及以上版本即可将 ViMax 接入 Codex 或 Claude Code。

## 安装

在 ViMax 的源码目录中执行：

```bash
uv tool install ".[mcp]"
```

在你的工作区中运行 `vimax init`，并在 `configs/agent.local.yaml` 中配置模型服务商。

## 通过 MCP 接入

把 `/path/to/workspace` 换成你初始化过的那个工作区：

```bash
codex mcp add vimax -- vimax mcp --workspace /path/to/workspace
claude mcp add --transport stdio vimax -- vimax mcp --workspace /path/to/workspace
```

如果客户端找不到 `vimax`，请使用 `command -v vimax` 返回的绝对路径。

## 或者加载插件

- **Codex：** 在 Plugins 目录中从仓库市场安装 ViMax。在仓库根目录下，等价的 CLI 命令是 `codex plugin marketplace add "$PWD"`，然后执行 `codex plugin add vimax@vimax-local`。安装完成后请开启一个新会话。
- **Claude Code：** 在你的 ViMax 工作区中运行 `claude --plugin-dir /path/to/ViMax/integrations/vimax`。

插件默认使用当前目录。如果要使用其他工作区，请在启动客户端之前设置 `VIMAX_WORKSPACE_ROOT`。

## 使用这些工具

- `vimax_plan` 根据已确认的创意、剧本或小说片段，在新项目中生成分镜脚本。
- `vimax_render` 渲染已有的 ViMax 会话。即使规划已经通过审批，渲染仍需单独确认。
- `vimax_status` 返回任务的进度、会话 ID、结果以及可用的产物路径。你也可以直接用会话 ID 查询产物。
- `vimax_agent` 把一轮对话委派给 ViMax，用于讨论创意、起草剧本或审阅项目文档。传入会话 ID 即可复用已有项目，同时附上该轮所需的上下文。

任务在后台运行，客户端断开后仍会继续。使用返回的任务 ID 检查结果。每个工作区同一时间只能运行一个 MCP 任务。

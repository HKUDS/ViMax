> 本文译自 ViMax 仓库的 `integrations/vimax/README.md`（HKUDS/ViMax，MIT 许可）。原文：https://github.com/HKUDS/ViMax

# ViMax

在 Codex 或 Claude Code 中使用 ViMax，可以让 ViMax agent 起草剧本、生成分镜产物、提交渲染队列或查看项目状态。安装 ViMax 时请带上 MCP extra，并确保 `vimax` 位于客户端进程的 PATH 中。用 `vimax init` 初始化工作区，并在其私有配置文件 `configs/agent.local.yaml` 中配置服务商。该插件会启动一个本地 stdio 服务，并且规划与渲染需要分别确认。

客户端配置与工作区选择，请参见 [ViMax 集成指南](../integrations/README.md)。

> 本文译自 ViMax 仓库的 `integrations/vimax/skills/create-video/SKILL.md`（HKUDS/ViMax，MIT 许可）。原文：https://github.com/HKUDS/ViMax

---
name: create-video
description: Use ViMax to plan a storyboard, render a video, or inspect a ViMax project or job.
---

1. 先确认用户想要的是创意转视频、剧本转视频还是小说转视频，并概括素材来源与需求。若用户要求写剧本，先在对话中起草。调用 `vimax_plan` 之前，必须就工作流和素材来源征得用户的明确同意。
2. 获得同意后，调用 `vimax_plan`，带上选定的 workflow 和 `confirmed: true`。它会新建一个项目并返回任务 ID。用 `vimax_status` 查看进度。规划完成后，把分镜路径和会话 ID 告知用户。
3. 渲染需要单独征得许可，因为渲染可能调用付费的图像与视频服务商。只有在此之后，才为该会话调用 `vimax_render`，并带上 `confirmed: true`。规划的通过不等于渲染的通过。
4. 用 `vimax_status` 检查渲染任务。完成后报告视频文件或场景目录。路径相对于 ViMax 工作区。如果结果为忙，说明已有其他任务在运行；不要为查询状态而重复提交。

当用户希望由 ViMax 自己起草剧本、讨论创意或审阅项目时，在有会话 ID 的情况下，用 `vimax_agent` 传入当前的简报与项目会话 ID。然后用 `vimax_status` 获取结果。这会使用 ViMax 配置的文本模型，但并不构成对任何一条流水线的授权。

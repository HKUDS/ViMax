# ViMax 中文文档

> 本分支是 [HKUDS/ViMax](https://github.com/HKUDS/ViMax) 的**简体中文翻译版**。
> 上游作者：Lingxuan Huang 等（港大数据科学实验室 HKUDS），MIT 许可证。
> 翻译整理：瑞哥观势（Eric）。

---

## 这是什么

ViMax 是一个 agentic video generation 框架：把创意（Idea2Video）、剧本（Script2Video）或小说（Novel2Video）做成多镜头视频。

它先规划故事和分镜，再在镜头之间复用角色参考图和关键帧，让人物和场景在切镜头后依然连贯。互不依赖的镜头可以并行生成，最后按分镜顺序合成成片。

**它自己不生成任何一帧画面。** 所有画面都来自你配置的外部模型（图像、视频），所有规划都来自你配置的对话模型。成本全部由你自己承担。

---

## 本仓库

本 fork 相对上游只做了一件事：**把上游没有中文版的文档翻译成简体中文**，放在 `zh-CN/` 目录。上游 `main` 分支保持原样，随时可以 `git diff main..zh-CN` 查看全部改动。

上游**已经有**简体中文原文的文档（`README_ZH.md`、`docs/models.zh-CN.md`）**不重复翻译**，只译真正的外文文档。

| 中文 | 对应上游 | 内容 |
|---|---|---|
| [`zh-CN/integrations-readme.zh-CN.md`](integrations-readme.zh-CN.md) | [`integrations/README.md`](https://github.com/HKUDS/ViMax/blob/main/integrations/README.md) | ViMax 与 Codex、Claude Code 集成：安装、MCP 接入、插件加载、四个工具的用法 |
| [`zh-CN/integrations-vimax-readme.zh-CN.md`](integrations-vimax-readme.zh-CN.md) | [`integrations/vimax/README.md`](https://github.com/HKUDS/ViMax/blob/main/integrations/vimax/README.md) | ViMax 插件本身的工作区约定与配置位置 |
| [`zh-CN/create-video-skill.zh-CN.md`](create-video-skill.zh-CN.md) | [`integrations/vimax/skills/create-video/SKILL.md`](https://github.com/HKUDS/ViMax/blob/main/integrations/vimax/skills/create-video/SKILL.md) | 技能主文件：规划与渲染**分别确认**的四步契约 |
| [`zh-CN/workflow.zh-CN.md`](workflow.zh-CN.md) | [`prompts/workflow.md`](https://github.com/HKUDS/ViMax/blob/main/prompts/workflow.md) | 三条工作流的完整 DAG、产物目录约定、工作流确认门禁 |
| [`zh-CN/agent.zh-CN.md`](agent.zh-CN.md) | [`prompts/agent.md`](https://github.com/HKUDS/ViMax/blob/main/prompts/agent.md) | Agent 核心循环契约：不许在无工具结果时声称已完成 |
| [`zh-CN/web-readme.zh-CN.md`](web-readme.zh-CN.md) | [`web/README.md`](https://github.com/HKUDS/ViMax/blob/main/web/README.md) | Web UI 的本地运行与生产模式 |

上游已有的中文文档（不重复翻译）：

- [`README_ZH.md`](https://github.com/HKUDS/ViMax/blob/main/README_ZH.md) —— 中文版主 README
- [`docs/models.zh-CN.md`](https://github.com/HKUDS/ViMax/blob/main/docs/models.zh-CN.md) —— 中文版模型配置

---

## 三条工作流

| 工作流 | 输入 | 产物目录 |
|---|---|---|
| `idea2video` | 一句话创意 | `.working_dir/<session>/idea2video/` |
| `script2video` | 确切的剧本正文 | `.working_dir/<session>/script2video/` |
| `novel2video` | 确切的小说正文 | `.working_dir/<session>/novel2video/` |

三条工作流的完整节点顺序见 [`zh-CN/workflow.zh-CN.md`](workflow.zh-CN.md)。

---

## 翻译约定

- 命令、配置路径、标识符（`vimax_plan`、`configs/agent.local.yaml`）**逐字保留不译**
- 代码块**逐字保留**
- 上游已有的中文文档不重复翻译
- 每个译本首行标注原文出处与许可证

---

## 许可

上游 ViMax 采用 MIT 许可证。译本沿用同一许可证。

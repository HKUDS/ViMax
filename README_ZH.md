<div align="center">

<picture>
    <img src="assets/vimax.svg" width="130px" style="border: none; box-shadow: none;" alt="ViMax Logo">
</picture>
</div>
<div align="center">
  <h1 align="center">ViMax: Agentic Video Generation</h1>
  <p align="center">
    <a href="https://trendshift.io/repositories/15299" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/repositories/15299" alt="HKUDS%2FViMax | Trendshift" width="250" height="55"/></a>
    <a href="https://trendshift.io/repositories/15299?utm_source=trendshift-badge&amp;utm_medium=badge&amp;utm_campaign=badge-trendshift-15299" target="_blank" rel="noopener noreferrer"><img src="https://trendshift.io/api/badge/trendshift/repositories/15299/weekly?language=Python" alt="HKUDS%2FViMax | Trendshift" width="250" height="55"/></a>
  </p>

  <div align="center">
  </div>

  <p align="center">
    <img src="https://img.shields.io/badge/Python-3.12-00d9ff?style=flat-square&logo=python&logoColor=white&labelColor=1a1a2e">
	<a href="https://github.com/astral-sh/uv"><img src="https://img.shields.io/badge/uv-Ready-ff6b6b?style=flat-square&logo=uv&logoColor=white&labelColor=1a1a2e"></a>
	<img src="https://img.shields.io/badge/License-MIT-4ecdc4?style=flat-square&logo=opensourceinitiative&logoColor=white" alt="MIT License">
    <a href="https://github.com/HKUDS/ViMax/releases/tag/v1.5.0"><img src="https://img.shields.io/badge/Version-v1.5.0-2563eb?style=flat-square&labelColor=1a1a2e" alt="ViMax v1.5.0"></a>
    <a href='https://www.youtube.com/@AI-Creator-is-here'><img src='https://img.shields.io/badge/YouTube-ff0000?style=flat-square&logo=youtube&logoColor=white&labelColor=1a1a2e' /></a>
    <a href='https://arxiv.org/abs/2606.07649'><img src='https://img.shields.io/badge/arXiv-2606.07649-b31b1b?style=flat-square&logo=arxiv&logoColor=white&labelColor=1a1a2e' /></a>
  </p>

  <p align="center">
    <a href="./Communication.md"><img src="https://img.shields.io/badge/Feishu-Group-07c160?style=flat-square&logo=lark&logoColor=white&labelColor=1a1a2e"></a>
    <a href="./Communication.md"><img src="https://img.shields.io/badge/WeChat-Group-07c160?style=flat-square&logo=wechat&logoColor=white&labelColor=1a1a2e"></a>
	<a href="readme.md"><img src="https://img.shields.io/badge/English-1a1a2e?style=flat-square"></a>
    <a href="README_ZH.md"><img src="https://img.shields.io/badge/中文版-1a1a2e?style=flat-square"></a>
    <a href="#quick-start"><img src="https://img.shields.io/badge/Quick%20Start-Get%20Started%20Now-FFC107?style=flat-square&logo=rocket&logoColor=white&labelColor=1a1a2e"></a>
  </p>

</div>

## 为什么选择 ViMax？

ViMax 将一个创意、一段剧本或一部小说转化为连贯的多镜头视频。它自主规划故事、设计分镜，并通过共享角色与场景参考素材，保持跨镜头的视觉一致性。在 **Adaptive Mode** 下，ViMax 根据创作意图、视觉质量与成本预算，自主决定每个镜头的实现方式，灵活结合代码渲染、已有素材、图像生成与视频扩散。你可以随时审阅分镜、锁定满意的镜头，并进行局部修改，无需从头生成。通过 [ViMax 插件](integrations/README.md)，你自己的 Agent 也可以与 ViMax 协作，参与从剧本创作到最终成片的整个过程。

[Web UI](#web-ui) · [快速开始](#quick-start)

https://github.com/user-attachments/assets/5bad46b2-8276-4e1d-9480-3522640744b2

## 动态

- **2026-12-31** OpenRouter 视频状态查询或下载临时失败时，ViMax 会重试，不重复提交任务（[#125](https://github.com/HKUDS/ViMax/pull/125)）。CLI 读取文件时超过字数上限即停止（[#122](https://github.com/HKUDS/ViMax/pull/122)）。
- **2026-12-30** 在 Adaptive Mode 下，素材改名后即使旧文件名被复用，`@` 仍指向原素材（[#123](https://github.com/HKUDS/ViMax/pull/123)）。
- **2026-12-29** 将文件搜索限定在工作区内，加强 Shell 执行防护（[#114](https://github.com/HKUDS/ViMax/pull/114)）。工具调用格式错误时，不再按默认参数执行（[#116](https://github.com/HKUDS/ViMax/pull/116)）。
- **2026-12-28** 修复直连 **MiniMax M4** 时多轮工具调用丢失上下文的问题（[#109](https://github.com/HKUDS/ViMax/pull/109)），加强 Web UI 文件访问与请求校验（[#112](https://github.com/HKUDS/ViMax/pull/112)），修复工作区配置读取问题并对错误信息中的密钥脱敏（[#120](https://github.com/HKUDS/ViMax/pull/120)）。
- **2026-12-25** [**Adaptive Mode**](web/README.md#adaptive-mode) 现在可以按需调用 ViMax 的故事规划、机位设计和关键帧筛选工具，并行渲染相互独立的镜头。[Web UI](#web-ui) 中的三种模式各自保留项目和会话，点击对话左侧的时间线即可跳回任意一轮。
- **2026-12-24** **ViMax 1.5.0** 推出 [**Adaptive Mode**](web/README.md#adaptive-mode)，成为 Web UI 新项目的默认创作模式。通用 Coding Agent 根据创作意图、视觉质量与预算，自主组合代码渲染、图像生成和视频扩散。支持 `@` 素材引用、多镜头联合生成，以及逐镜锁定与局部修改。
- **2026-12-23** **Web UI** 在项目文件超过 400 个时仍可编辑和重新生成分镜。（[PR #101](https://github.com/HKUDS/ViMax/pull/101)）
- **2026-12-22** **Script2Video** 优先生成其他机位依赖的关键帧。（[PR #108](https://github.com/HKUDS/ViMax/pull/108)）
- **2026-12-21** **Idea2Video** 现在会逐场核对剧本，确认每个场景都有分镜、机位规划和镜头描述后，才开始生成角色图和渲染视频。（[PR #107](https://github.com/HKUDS/ViMax/pull/107)）
- **2026-12-18** **ViMax 1.4.1** 在 **Code to Video** 生成首张图片或首段视频后锁定项目画幅，避免后续镜头混用横屏和竖屏。（[PR #104](https://github.com/HKUDS/ViMax/pull/104)）
- **2026-12-17** **ViMax 1.4.0** 在 Web UI 中新增 [**Code to Video**](web/README.md#code-to-video) 模式。Pi 可以自行设计分镜，也可以修改已有分镜，再编写代码在本地逐镜渲染并合成影片，无需调用视频生成模型。
- **2026-12-16** 提升渲染稳定性，修复机位依赖导致的死锁问题，并加强项目恢复时的机位树完整性校验。（[PR #100](https://github.com/HKUDS/ViMax/pull/100)）
- **2026-12-15** 🎬 Web UI 聊天区顶部新增模式切换。
- **2026-12-14** 🛠️ 提升渲染稳定性，避免下载中断导致关键帧和视频片段残缺。（[PR #99](https://github.com/HKUDS/ViMax/pull/99)）
- **2026-12-11** 🚀 **ViMax 1.3.0：** 在聊天中切换模型和画幅，随时补充指令；对话时可在侧栏查看剧本与分镜，修改单个镜头的提示词，只重新生成该镜头的关键帧或视频。新增脚本化 CLI、可选的 Bash 工具与提示词技能，并接入 Nano Banana 3、HappyWan 和 MiniMax M4。
- **2026-12-06** 🎬 新增 **MiniMax H3 Max** 视频模型，支持文生视频和图生视频，可指定首尾关键帧。

<details>
<summary>往期动态</summary>

- **2026-07-20** 🚀 **ViMax v1.2.0** 发布 Web UI，支持命名项目、Agent Loop 对话、产物与分镜预览、渲染检查点、文件上传、供应商设置和深色模式。
- **2026-07-17** 🎬 新增 OpenRouter GPT Image 2 图像生成与 Seedance 2.0 Fast 视频生成支持。

</details>

## 视频演示

<table>
<tr>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/c2fb27b0-218c-4976-b3d6-2abf8ea06be7" controls width="100%"></video>
</td>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/bfa566a8-688d-4d53-a9e2-6cedeb4a399d" controls width="100%"></video>
</td>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/49f61134-4f78-4285-9a9e-bb5e3e0c4abf" controls width="100%"></video>
</td>
</tr>
<tr>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/a950f449-a15c-449b-a1b8-c393951aa9be" controls width="100%"></video>
</td>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/bb3ff0fd-9433-4806-886a-3f77b61d06ec" controls width="100%"></video>
</td>
<td align="center" width="33%">
  <video src="https://github.com/user-attachments/assets/2624a3f0-9f66-4fa4-b527-45c0ea0353fc" controls width="100%"></video>
</td>
</tr>
</table>

## Web UI

<div align="center">
  <img src="assets/vimax-web-ui-adaptive.png" width="100%" alt="ViMax 的 Adaptive Mode 工作区：左侧为项目列表，中间是创作输入框，右侧为分镜面板">
</div>

在浏览器中与 ViMax 对话，查看项目产物、逐镜预览分镜并跟踪渲染进度。

新项目默认使用 [Adaptive Mode](web/README.md#adaptive-mode)。用 `@` 指定参考素材，Pi 可以自主选择代码渲染、复用素材，或调用付费模型生成图片和视频。在 Storyboard 中可以预览不同版本，锁定满意的镜头。

选择 **Workflow Mode** 使用原有 ViMax 流程，或切换到 [Code to Video](web/README.md#code-to-video)，不调用视频生成模型，在本地编写代码渲染成片。

<a name="quick-start"></a>

## 快速开始

使用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 从 PyPI 安装 ViMax。需要 Python 3.12 或更高版本，支持 Linux 和 Windows。

```bash
uv tool install vimax
mkdir my-vimax-project
cd my-vimax-project
vimax init
```

按[模型配置指南](docs/models.zh-CN.md)填写 `configs/agent.local.yaml`，然后在项目目录运行 `vimax agent`。会话和生成文件都保存在该目录中。

如需从脚本、Codex 或 Claude Code 使用 ViMax，请参阅 [CLI、MCP、插件与提示词技能指南](integrations/README.md)。

<details>
<summary>模型配置与关键帧筛选</summary>

完整字段见[配置模板](configs/agent.example.yaml)。不想把密钥写进文件时，可设置环境变量 `VIMAX_LLM_API_KEY`、`VIMAX_IMAGE_API_KEY` 和 `VIMAX_VIDEO_API_KEY`。

默认情况下，ViMax 为每个关键帧并行生成两张候选图，由支持视觉输入的聊天模型选出一张。将 `num_candidates` 设为 `1` 即可只生成一张，跳过筛选。

```yaml
image_selection:
  num_candidates: 2
```

</details>

<details>
<summary>使用终端或浏览器界面</summary>

两种界面共用项目配置和会话。Adaptive 和 Code to Video 需要 Node.js 22.19 或更高版本，Workflow Mode 需要 Node.js 18 或更高版本。每个工作区、每个 ViMax 版本只需安装一次界面依赖。

**终端**

```bash
vimax ui-install tui
vimax tui
```

运行 `vimax tui new` 新建会话，或用 `vimax tui resume <session_id>` 恢复指定会话。

**浏览器**

```bash
vimax ui-install web
vimax web
```

打开 [127.0.0.1:4173](http://127.0.0.1:4173/)。服务默认只监听本机回环地址。访问远程工作区时，在本地电脑运行：

```bash
ssh -N -L 4173:127.0.0.1:4173 <user>@<server>
```

如需更改服务端口，设置 `VIMAX_WEB_PORT`。

</details>

<details>
<summary>从源码运行或直接调用视频管线</summary>

```bash
git clone https://github.com/HKUDS/ViMax.git
cd ViMax
uv sync
cp -n configs/agent.example.yaml configs/agent.local.yaml
```

配置模型后，运行 `uv run python main_agent.py` 启动 Agent。使用 TUI 时，先运行 `npm --prefix ui ci`，再运行 `./vimax tui`；使用 Web UI 时，先运行 `npm --prefix web ci`，再运行 `./vimax web`。

也可以不启动会话，直接运行管线。在对应的 YAML 文件中配置模型，在入口脚本中填写输入内容、创作要求 `user_requirement` 和风格 `style`：

| 管线 | 输入变量 | 配置文件 | 运行命令 |
| --- | --- | --- | --- |
| Idea2Video | `idea` | [idea2video.yaml](configs/idea2video.yaml) | `uv run python main_idea2video.py` |
| Script2Video | `script` | [script2video.yaml](configs/script2video.yaml) | `uv run python main_script2video.py` |

</details>

## 引用

如果 ViMax 对你的研究有所帮助，欢迎引用我们的[技术报告](https://arxiv.org/abs/2606.07649)：

```bibtex
@misc{huang2026vimaxagenticvideogeneration,
  title         = {{ViMax}: Agentic Video Generation},
  author        = {Lingxuan Huang and Sizhe He and Hengji Zhou and Liqiang Nie and Lianghao Xia and Chao Huang},
  year          = {2026},
  eprint        = {2606.07649},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CV},
  url           = {https://arxiv.org/abs/2606.07649}
}
```

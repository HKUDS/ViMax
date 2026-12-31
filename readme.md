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

## Why ViMax?

ViMax turns an idea, a screenplay, or a novel into a coherent multi-shot video. It plans the story, builds storyboards, and maintains visual consistency across shots through shared character and scene references. With **Adaptive Mode**, ViMax autonomously combines code-based rendering, existing footage, image generation, and video diffusion based on creative intent, visual quality, and budget. You can review storyboards, lock individual shots, and refine specific moments without starting over. Through the [ViMax plugin](integrations/README.md), your own agent can collaborate with ViMax throughout the creative process, from script development to the final cut.

[Web UI](#web-ui) · [Quick start](#quick-start)

https://github.com/user-attachments/assets/5bad46b2-8276-4e1d-9480-3522640744b2

## News

- **2026-12-31** ViMax retries OpenRouter status checks and downloads without resubmitting video jobs ([#125](https://github.com/HKUDS/ViMax/pull/125)). The CLI stops reading oversized files at the character limit ([#122](https://github.com/HKUDS/ViMax/pull/122)).
- **2026-12-30** Adaptive Mode now keeps `@` references intact when assets are renamed and their old filenames are reused ([#123](https://github.com/HKUDS/ViMax/pull/123)).
- **2026-12-29** Restricted file searches to the workspace and hardened shell execution ([#114](https://github.com/HKUDS/ViMax/pull/114)). Malformed tool calls no longer run with default arguments ([#116](https://github.com/HKUDS/ViMax/pull/116)).
- **2026-12-28** Fixed multi-turn tool calls with the **MiniMax M4** API ([#109](https://github.com/HKUDS/ViMax/pull/109)), tightened Web UI file and request checks ([#112](https://github.com/HKUDS/ViMax/pull/112)), and fixed workspace settings and credential redaction in errors ([#120](https://github.com/HKUDS/ViMax/pull/120)).
- **2026-12-25** [**Adaptive Mode**](web/README.md#adaptive-mode) can now use ViMax to plan stories and camera angles, select keyframes, and render independent shots in parallel. The [Web UI](#web-ui) keeps projects and chats separate for each mode. Use the conversation timeline to jump back to any turn.
- **2026-12-24** **ViMax 1.5.0** introduces [**Adaptive Mode**](web/README.md#adaptive-mode), the default for new Web UI projects. A general-purpose coding agent chooses between code rendering, image generation, and video diffusion based on creative intent, visual quality, and budget. Reference assets with `@`, generate multiple shots in a single take, and refine individual shots without starting over.
- **2026-12-23** **Web UI**: Edit and regenerate shots even in projects with over 400 files. ([PR #101](https://github.com/HKUDS/ViMax/pull/101))
- **2026-12-22** **Script2Video** now prioritizes keyframes that other cameras depend on. ([PR #108](https://github.com/HKUDS/ViMax/pull/108))
- **2026-12-21** **Idea2Video** now checks that every scene in the script has a storyboard, a camera plan, and shot descriptions before generating character portraits or rendering video. ([PR #107](https://github.com/HKUDS/ViMax/pull/107))
- **2026-12-18** **ViMax 1.4.1** locks the project aspect ratio in **Code to Video** after the first image or clip is rendered. ([PR #104](https://github.com/HKUDS/ViMax/pull/104))
- **2026-12-17** **ViMax 1.4.0** adds [**Code to Video**](web/README.md#code-to-video) to the Web UI. Pi can draft or revise a storyboard, then write code to render each shot locally and assemble the final cut. No video generation model is required.
- **2026-12-16** Improved rendering reliability by preventing camera dependency deadlocks and validating cached camera trees when resuming projects. ([PR #100](https://github.com/HKUDS/ViMax/pull/100))
- **2026-12-15** 🎬 Added a creation mode selector to the Web UI.
- **2026-12-14** 🛠️ Improved rendering reliability by preventing interrupted downloads from leaving incomplete keyframes and video clips. ([PR #99](https://github.com/HKUDS/ViMax/pull/99))
- **2026-12-11** 🚀 **ViMax 1.3.0:** Switch models and aspect ratios from chat, steer the agent mid-turn, and review scripts and storyboards side by side with the conversation. Edit a shot prompt and regenerate just its keyframe or clip. This update also adds a scripting CLI, opt-in Bash and prompt skills, and support for Nano Banana 3, HappyWan, and MiniMax M4.
- **2026-12-06** 🎬 Added **MiniMax H3 Max** for text-to-video and image-to-video generation, with optional first and last keyframes.

<details>
<summary>Earlier news</summary>

- **2026-07-20** 🚀 **ViMax v1.2.0** introduces the Web UI with named projects, Agent Loop conversations, artifact and storyboard previews, render checkpoints, file uploads, provider settings, and dark mode.
- **2026-07-17** 🎬 OpenRouter GPT Image 2 image generation and Seedance 2.0 Fast video generation support added.
- **2026-06-28** 🛠️ Agent Loop and TUI stability update: stronger LLM retries, persistent render status, landscape image guards, and Script2Video resume fixes.
- **2026-06-09** 📄 Technical report released.
- **2026-06-08** 🤖 Agents Loop + TUI workflow integrated for interactive planning, revision, rendering control, session reuse, and context compaction.
- **2026-06-07** 📖 Novel2Video workflow released.
- **2026-06-01** 🎬 Google Omni video generator support added.
- **2026-03-23** ⚡ MiniMax chat model provider support added.

</details>

## Video demos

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
  <img src="assets/vimax-web-ui-adaptive.png" width="100%" alt="ViMax in Adaptive Mode with the project list on the left, the prompt box in the center, and the Storyboard panel on the right">
</div>

Chat with ViMax, inspect project artifacts, browse storyboards shot by shot, and track rendering in the browser.

New projects open in [Adaptive Mode](web/README.md#adaptive-mode). Tag references with `@` and let Pi choose between code, existing footage, and paid image or video generation. Review takes and lock individual shots in Storyboard.

Choose **Workflow Mode** for the original ViMax pipeline or [Code to Video](web/README.md#code-to-video) to render locally without a video model.

## Quick start

Install ViMax from PyPI with [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.12 or newer (Linux or Windows):

```bash
uv tool install vimax
mkdir my-vimax-project
cd my-vimax-project
vimax init
```

Follow the [model configuration guide](docs/models.md) to set up `configs/agent.local.yaml`, then run `vimax agent` in the project directory. Sessions and generated files stay in that directory.

For scripts and other agents, see the [CLI, MCP, plugin and prompt skills guide](integrations/README.md).

<details>
<summary>Model configuration and keyframe selection</summary>

See the [configuration template](configs/agent.example.yaml) for all fields. To keep keys outside the file, set `VIMAX_LLM_API_KEY`, `VIMAX_IMAGE_API_KEY`, and `VIMAX_VIDEO_API_KEY`.

By default, ViMax generates two candidate images per keyframe in parallel and uses a vision-capable chat model to select one. Set `num_candidates` to `1` for one image per keyframe without selection.

```yaml
image_selection:
  num_candidates: 2
```

</details>

<details>
<summary>Use the terminal or browser interface</summary>

Both interfaces share the project's configuration and sessions. Install the interface once per workspace and ViMax version. Use Node.js 22.19+ for Adaptive and Code to Video, or 18+ for Workflow Mode.

**Terminal**

```bash
vimax ui-install tui
vimax tui
```

Use `vimax tui new` to start another session, or `vimax tui resume <session_id>` to reopen one.

**Browser**

```bash
vimax ui-install web
vimax web
```

Open [127.0.0.1:4173](http://127.0.0.1:4173/). The server listens on the loopback interface by default. To access a remote workspace, run this on your local computer:

```bash
ssh -N -L 4173:127.0.0.1:4173 <user>@<server>
```

Set `VIMAX_WEB_PORT` to change the server port.

</details>

<details>
<summary>Run from source or use a pipeline directly</summary>

```bash
git clone https://github.com/HKUDS/ViMax.git
cd ViMax
uv sync
cp -n configs/agent.example.yaml configs/agent.local.yaml
```

After configuring your providers, run `uv run python main_agent.py`. For the TUI, run `npm --prefix ui ci` then `./vimax tui`; for the Web UI, run `npm --prefix web ci` then `./vimax web`.

To run a pipeline without an agent session, configure its providers in the matching YAML file and edit the input, `user_requirement`, and `style` in the entry script:

| Pipeline | Input | Configuration | Run |
| --- | --- | --- | --- |
| Idea2Video | `idea` | [idea2video.yaml](configs/idea2video.yaml) | `uv run python main_idea2video.py` |
| Script2Video | `script` | [script2video.yaml](configs/script2video.yaml) | `uv run python main_script2video.py` |

</details>

## Citation

If you find ViMax helpful, please consider citing our [technical report](https://arxiv.org/abs/2606.07649):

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

### Optional Pixel Router render backend

Set `PIXELROUTER_API_KEY` in the launching environment (live, billed per output). Replace the two generator blocks in a pipeline YAML file. Keep the other sections unchanged.

```yaml
image_generator:
  class_path: tools.pixelrouter.PixelRouterImage
  init_args: {model: auto, max_cost: 0.10, upload_references: false}
video_generator:
  class_path: tools.pixelrouter.PixelRouterVideo
  init_args: {model: auto, max_cost: 0.80, upload_references: false}
```

For storyboards with local inputs, enable `upload_references` only for files you may share. Up to four reference images or two video frames (first, last) are sent to temporary URLs readable by anyone with the link for up to two hours. Use JPEG, PNG or WebP up to 8 MiB each. The selected model must support the inputs. Save results immediately and check the job before resubmitting after an interruption.

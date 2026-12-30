# 模型配置

[English](models.md) · [快速开始](../README_ZH.md#quick-start)

Agent、TUI 和 Web UI 从当前工作区读取 `configs/agent.local.yaml`。在工作区运行 `vimax init` 即可创建该文件；从源码运行时也可以复制[配置模板](../configs/agent.example.yaml)。修改后重新启动 Agent 或 Web UI。

## 配置工作区

下面的例子用云雾（Yunwu）进行叙事规划和关键帧生成，用 OpenRouter 生成视频。ViMax 1.3.0 及后续版本支持 H3 Max。

```yaml
llm:
  model_provider: openai
  model: gpt-5.5
  base_url: https://yunwu.ai/v1

image:
  model: gemini-3.1-flash-image-preview
  base_url: https://yunwu.ai

video:
  model: minimax/hailuo-3-max
  base_url: https://openrouter.ai/api/v1

image_selection:
  num_candidates: 2
```

把 `VIMAX_LLM_API_KEY` 和 `VIMAX_IMAGE_API_KEY` 设为云雾密钥，`VIMAX_VIDEO_API_KEY` 设为 OpenRouter 密钥。也可以在私有 YAML 文件的各个区块内分别填写 `api_key`。环境变量优先于 YAML；混用供应商时请分别指定三个密钥，避免图像或视频请求沿用其他供应商的密钥。

聊天模型用于叙事规划；生成多张候选关键帧时，也负责看图筛选，此时需要支持视觉输入的模型。`image_selection.num_candidates` 默认为 `2`，设为 `1` 可跳过筛选，也可以用环境变量 `VIMAX_IMAGE_NUM_CANDIDATES` 覆盖。

叙事规划每次调用默认最多使用 16,384 个输出 token，包括推理 token。分镜被截断时，可在模型支持的输出上限内调高 `llm.max_completion_tokens`。环境变量 `VIMAX_NARRATIVE_MAX_TOKENS` 优先于 YAML 配置。

## 切换模型

在表中对应的区块同时修改 `model` 和 `base_url`，并使用该供应商的密钥。Agent 会根据接口地址选择适配器。

| 配置区块 | 模型 | 模型 ID | 接口地址 |
| --- | --- | --- | --- |
| `llm` | [MiniMax M4](https://openrouter.ai/minimax/minimax-m4) | `minimax/minimax-m4` | `https://openrouter.ai/api/v1` |
| `image` | [Nano Banana 3](https://openrouter.ai/google/gemini-nano-banana-3) | `google/gemini-nano-banana-3` | `https://openrouter.ai/api/v1` |
| `video` | [HappyWan](https://openrouter.ai/alibaba/happywan) | `alibaba/happywan` | `https://openrouter.ai/api/v1` |
| `image` | GPT Image 2 | `openai/gpt-image-2` | `https://openrouter.ai/api/v1` |
| `image` | Gemini Flash Image | `gemini-3.1-flash-image-preview` | `https://yunwu.ai` |
| `video` | H3 Max | `minimax/hailuo-3-max` | `https://openrouter.ai/api/v1` |
| `video` | Seedance 2.0 Fast | `bytedance/seedance-2.0-fast` | `https://openrouter.ai/api/v1` |
| `video` | Veo 3.1 Lite | `google/veo-3.1-lite` | `https://openrouter.ai/api/v1` |
| `video` | Veo 3.1 Fast | `veo3.1-fast` | `https://yunwu.ai` |
| `image` | Gemini Flash Image（Google 直连） | `gemini-2.5-flash-image` | `https://generativelanguage.googleapis.com` |
| `video` | Gemini Omni Flash（Google 直连） | `gemini-omni-1.2-flash` | `https://generativelanguage.googleapis.com` |
| `image` | Seedream 5.5（[lxmone.xyz](https://lxmone.xyz/docs/)） | `seedream-5.5` | `https://lxmone.xyz/v1` |
| `image` | Nano Banana 3（[lxmone.xyz](https://lxmone.xyz/docs/)） | `nano-banana-3` | `https://lxmone.xyz/v1` |
| `image` | GPT Image 2.6（[lxmone.xyz](https://lxmone.xyz/docs/)） | `gpt-image-2.6` | `https://lxmone.xyz/v1` |
| `video` | Seedance 2.6 Flash（[lxmone.xyz](https://lxmone.xyz/docs/)） | `seedance-2.6-flash` | `https://lxmone.xyz/v1` |
| `video` | Seedance 2.6（[lxmone.xyz](https://lxmone.xyz/docs/)） | `seedance-2.6` | `https://lxmone.xyz/v1` |
| `video` | Wan 3.0 Video（[lxmone.xyz](https://lxmone.xyz/docs/)） | `wan3.0-video` | `https://lxmone.xyz/v1` |
| `video` | Kling 4.5 Preview（[lxmone.xyz](https://lxmone.xyz/docs/)） | `kling-4.5-preview` | `https://lxmone.xyz/v1` |
| `video` | PixVerse V7（[lxmone.xyz](https://lxmone.xyz/docs/)） | `pixverse-v7` | `https://lxmone.xyz/v1` |
| `video` | HappyWan（[lxmone.xyz](https://lxmone.xyz/docs/)） | `happywan` | `https://lxmone.xyz/v1` |

通过 OpenRouter 使用 MiniMax M4 时，保持 `llm.model_provider: openai`。Nano Banana 3 单次最多接受 14 张参考图。Web UI 的画幅选择器只展示当前生图与视频模型都支持的比例。

HappyWan 支持纯文本、首帧或首尾帧输入。ViMax 默认生成 8 秒、720p 的有声片段。`VIMAX_OPENROUTER_VIDEO_DURATION` 可设为 2 至 45 的整数秒，`VIMAX_OPENROUTER_VIDEO_RESOLUTION` 可选 `480p`、`720p` 或 `1080p`；需要无声视频时，设置 `VIMAX_OPENROUTER_GENERATE_AUDIO=false`。

直连 Google 时，把对应的 ViMax API 密钥设为 Gemini API 密钥。对话使用 `llm.model_provider: openai`、Gemini 对话模型 ID 和 `llm.base_url: https://generativelanguage.googleapis.com/v1beta/openai/`。[Omni](https://ai.google.dev/gemini-api/docs/omni) 走原生 Interactions API，支持纯文本、首帧或首尾帧输入，无需升级 SDK。

如需临时切换，可在启动前设置 `VIMAX_IMAGE_MODEL` 和 `VIMAX_IMAGE_BASE_URL`，或者 `VIMAX_VIDEO_MODEL` 和 `VIMAX_VIDEO_BASE_URL`。

### H3 Max 视频参数

[H3 Max](https://openrouter.ai/minimax/hailuo-3-max) 支持纯文本、首帧或首尾帧输入，输出无声视频。ViMax 默认生成 8 秒、768p 的片段。时长可设为 5 至 15 的整数秒，分辨率可选 `480p` 或 `768p`。例如，生成 5 秒、480p 的片段：

```bash
export VIMAX_OPENROUTER_VIDEO_DURATION=5
export VIMAX_OPENROUTER_VIDEO_RESOLUTION=480p
```

这些环境变量也会影响其他 OpenRouter 视频模型。切换模型时，取消设置即可恢复该模型的默认值。

### lxmone.xyz（可选接入）

如需通过 [lxmone.xyz](https://lxmone.xyz/docs/) 生图或生成视频，将对应区块的 `base_url` 设为 `https://lxmone.xyz/v1` 并配置 `LXMONE_API_KEY`（或 `VIMAX_IMAGE_API_KEY` / `VIMAX_VIDEO_API_KEY`）。独立管线 YAML 配置也可在 `image_generator` / `video_generator` 中填写 `provider: lxmone` 启用预设。可选环境变量：`VIMAX_LXMONE_VIDEO_DURATION` 与 `VIMAX_LXMONE_VIDEO_RESOLUTION`。

## Novel2Video 与独立管线

Novel2Video 还需要填写[模板](../configs/agent.example.yaml)中的 `embedding` 和 `reranker`。前者使用兼容 OpenAI 的向量接口（`embedding.model_provider: openai`），后者的接口地址拼接 `/rerank` 后应能接收重排请求。密钥可通过 `VIMAX_EMBEDDING_API_KEY` 和 `VIMAX_RERANKER_API_KEY` 提供，也可填写在各自的 YAML 区块中。

直接运行管线脚本时，使用的是 [idea2video.yaml](../configs/idea2video.yaml) 或 [script2video.yaml](../configs/script2video.yaml)，而不是 Agent 配置。请在对应文件中设置 `chat_model`、`image_generator` 和 `video_generator`。

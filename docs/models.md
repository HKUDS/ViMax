# Model configuration

[简体中文](models.zh-CN.md) · [Quick start](../readme.md#quick-start)

The agent, TUI, and Web UI read `configs/agent.local.yaml` from the workspace. Run `vimax init` there to create it, or copy the [configuration template](../configs/agent.example.yaml) when running from source. Restart the agent or Web UI after changing settings.

## Configure a workspace

This example uses Yunwu for planning and keyframes, and OpenRouter for video. H3 Max is supported in ViMax 1.3.0 and later.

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

Set `VIMAX_LLM_API_KEY` and `VIMAX_IMAGE_API_KEY` to your Yunwu key, and `VIMAX_VIDEO_API_KEY` to your OpenRouter key. Alternatively, put an `api_key` in each section of the private YAML file. Environment variables take precedence: when mixing providers, set all three keys explicitly so a media request does not reuse a key from a different provider.

The chat model handles planning and, when multiple keyframes are generated, visual selection. Use a vision-capable chat model for selection. Set `image_selection.num_candidates` to `1` to skip it; the default is `2`. You can override this with `VIMAX_IMAGE_NUM_CANDIDATES`.

Narrative planning defaults to a completion budget of 16,384 tokens per call, including reasoning tokens. If a storyboard is cut off, increase `llm.max_completion_tokens` within your model's output limit. The environment variable `VIMAX_NARRATIVE_MAX_TOKENS` overrides the YAML setting.

## Switch models

Change both `model` and `base_url` in the indicated section and use a key for that service. The agent selects the media adapter from the URL.

| Section | Model | Model ID | Base URL |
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
| `image` | Gemini Flash Image (Google direct) | `gemini-2.5-flash-image` | `https://generativelanguage.googleapis.com` |
| `video` | Gemini Omni Flash (Google direct) | `gemini-omni-1.2-flash` | `https://generativelanguage.googleapis.com` |
| `image` | Seedream 5.5 ([lxmone.xyz](https://lxmone.xyz/docs/)) | `seedream-5.5` | `https://lxmone.xyz/v1` |
| `image` | Nano Banana 3 ([lxmone.xyz](https://lxmone.xyz/docs/)) | `nano-banana-3` | `https://lxmone.xyz/v1` |
| `image` | GPT Image 2.6 ([lxmone.xyz](https://lxmone.xyz/docs/)) | `gpt-image-2.6` | `https://lxmone.xyz/v1` |
| `video` | Seedance 2.6 Flash ([lxmone.xyz](https://lxmone.xyz/docs/)) | `seedance-2.6-flash` | `https://lxmone.xyz/v1` |
| `video` | Seedance 2.6 ([lxmone.xyz](https://lxmone.xyz/docs/)) | `seedance-2.6` | `https://lxmone.xyz/v1` |
| `video` | Wan 3.0 Video ([lxmone.xyz](https://lxmone.xyz/docs/)) | `wan3.0-video` | `https://lxmone.xyz/v1` |
| `video` | Kling 4.5 Preview ([lxmone.xyz](https://lxmone.xyz/docs/)) | `kling-4.5-preview` | `https://lxmone.xyz/v1` |
| `video` | PixVerse V7 ([lxmone.xyz](https://lxmone.xyz/docs/)) | `pixverse-v7` | `https://lxmone.xyz/v1` |
| `video` | HappyWan ([lxmone.xyz](https://lxmone.xyz/docs/)) | `happywan` | `https://lxmone.xyz/v1` |

For MiniMax M4 on OpenRouter, keep `llm.model_provider: openai`. Nano Banana 3 accepts up to 14 reference images per request. In the Web UI, the aspect ratio picker lists formats supported by **both** the selected image and video models.

HappyWan accepts text, a first frame, or first and last frames. ViMax defaults to 8 seconds at 720p with audio enabled. Set `VIMAX_OPENROUTER_VIDEO_DURATION` to 2–45 whole seconds, `VIMAX_OPENROUTER_VIDEO_RESOLUTION` to `480p`, `720p`, or `1080p`, and `VIMAX_OPENROUTER_GENERATE_AUDIO=false` for silent video.

For Google direct, set the corresponding ViMax API key to your Gemini API key. For chat, use `llm.model_provider: openai`, the Gemini chat model ID, and `llm.base_url: https://generativelanguage.googleapis.com/v1beta/openai/`. [Omni](https://ai.google.dev/gemini-api/docs/omni) uses the native Interactions API and accepts text, a first frame, or first and last frames. No SDK upgrade is required.

For a temporary switch, set `VIMAX_IMAGE_MODEL` and `VIMAX_IMAGE_BASE_URL`, or `VIMAX_VIDEO_MODEL` and `VIMAX_VIDEO_BASE_URL`, before starting ViMax.

### H3 Max video options

[H3 Max](https://openrouter.ai/minimax/hailuo-3-max) accepts text, a first frame, or first and last frames. It produces silent clips. ViMax defaults to 8 seconds at 768p; choose a whole number of seconds from 5 to 15 and either `480p` or `768p`. For a 5-second clip at 480p:

```bash
export VIMAX_OPENROUTER_VIDEO_DURATION=5
export VIMAX_OPENROUTER_VIDEO_RESOLUTION=480p
```

These variables apply to other OpenRouter video models too. Unset them when switching models to restore that model's defaults.

### lxmone.xyz (opt-in)

To use [lxmone.xyz](https://lxmone.xyz/docs/) for image or video generation, set `base_url: https://lxmone.xyz/v1` and export `LXMONE_API_KEY` (or `VIMAX_IMAGE_API_KEY` / `VIMAX_VIDEO_API_KEY`). Standalone YAML configs can also opt in with `provider: lxmone` under `image_generator` / `video_generator`. Optional overrides: `VIMAX_LXMONE_VIDEO_DURATION` and `VIMAX_LXMONE_VIDEO_RESOLUTION`.

## Novel2Video and direct pipelines

Novel2Video also needs the `embedding` and `reranker` sections in the [template](../configs/agent.example.yaml). Use an OpenAI-compatible embedding endpoint (`embedding.model_provider: openai`) and a reranker whose base URL accepts `/rerank`. Provide their keys through `VIMAX_EMBEDDING_API_KEY` and `VIMAX_RERANKER_API_KEY` or the corresponding YAML fields.

The standalone entry scripts use [idea2video.yaml](../configs/idea2video.yaml) and [script2video.yaml](../configs/script2video.yaml) instead of the agent file. Configure their `chat_model`, `image_generator`, and `video_generator` entries in those files.

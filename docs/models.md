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
| `llm` | GPT 6.1 Sol (Orvado) | `gpt-6.1-sol` | `https://orvado.dev/v1` |
| `llm` | Gemini 4 Neon (Orvado) | `gemini-4-neon` | `https://orvado.dev/v1` |
| `image` | Nano Banana 3 (Orvado) | `nano-banana-3` | `https://orvado.dev/v1` |
| `image` | GPT Image 2.6 Sunburst (Orvado) | `gpt-image-2.6-sunburst` | `https://orvado.dev/v1` |
| `video` | Kling 4.0 (Orvado) | `kling-4.0` | `https://orvado.dev/v1` |
| `video` | Seedance 2.6 Flash (Orvado) | `seedance-2.6-flash` | `https://orvado.dev/v1` |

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

### Single-key setup with Orvado

[Orvado](https://orvado.dev) routes chat, image, and async video requests through one endpoint (`https://orvado.dev/v1`) and a single `ORVADO_API_KEY`. Copy [configs/orvado.yaml](../configs/orvado.yaml) to `configs/agent.local.yaml` and export your key:

```bash
cp configs/orvado.yaml configs/agent.local.yaml
export ORVADO_API_KEY=your_key
```

When `base_url` is set to `https://orvado.dev/v1`, ViMax reads `ORVADO_API_KEY` automatically for LLM, image, and video calls (explicit `VIMAX_*_API_KEY` variables still take precedence). Orvado video calls default to 5 seconds at the model's default resolution (`720p` for `kling-4.0` and `seedance-2.6-flash`, `1080p` for `magi-2`). Override them with `VIMAX_ORVADO_VIDEO_DURATION`, `VIMAX_ORVADO_VIDEO_RESOLUTION`, and `VIMAX_ORVADO_GENERATE_AUDIO` (for audio-capable models such as Seedance 2.6 and MAGI-2).

## Novel2Video and direct pipelines

Novel2Video also needs the `embedding` and `reranker` sections in the [template](../configs/agent.example.yaml). Use an OpenAI-compatible embedding endpoint (`embedding.model_provider: openai`) and a reranker whose base URL accepts `/rerank`. Provide their keys through `VIMAX_EMBEDDING_API_KEY` and `VIMAX_RERANKER_API_KEY` or the corresponding YAML fields.

The standalone entry scripts use [idea2video.yaml](../configs/idea2video.yaml) and [script2video.yaml](../configs/script2video.yaml) instead of the agent file. Ready-to-use single-key Orvado templates are also provided in [idea2video_orvado.yaml](../configs/idea2video_orvado.yaml) and [script2video_orvado.yaml](../configs/script2video_orvado.yaml). Configure their `chat_model`, `image_generator`, and `video_generator` entries in those files.

# Model configuration

[简体中文](models.zh-CN.md) · [Quick start](../readme.md#quick-start)

The agent, TUI, and Web UI read `configs/agent.local.yaml` from the workspace. Run `vimax init` there to create it, or copy the [configuration template](../configs/agent.example.yaml) when running from source. Restart the agent or Web UI after changing settings.

## Configure a workspace

This example uses Yunwu for planning and keyframes, and OpenRouter for video. H3 Max requires a ViMax version that includes its adapter; use the GitHub checkout if you installed PyPI v1.2.0.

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

## Switch an image or video model

Change both `model` and `base_url` in the indicated section and use a key for that service. The agent selects the media adapter from the URL.

| Section | Model | Model ID | Base URL |
| --- | --- | --- | --- |
| `image` | GPT Image 2 | `openai/gpt-image-2` | `https://openrouter.ai/api/v1` |
| `image` | Gemini Flash Image | `gemini-3.1-flash-image-preview` | `https://yunwu.ai` |
| `image` | Gemini Image (Google AI) | `gemini-3.1-flash-image` / `gemini-2.5-flash-image` | `https://generativelanguage.googleapis.com` |
| `video` | H3 Max | `minimax/hailuo-3-max` | `https://openrouter.ai/api/v1` |
| `video` | Seedance 2.0 Fast | `bytedance/seedance-2.0-fast` | `https://openrouter.ai/api/v1` |
| `video` | Veo 3.1 Lite | `google/veo-3.1-lite` | `https://openrouter.ai/api/v1` |
| `video` | Veo 3.1 Fast | `veo3.1-fast` | `https://yunwu.ai` |
| `video` | Gemini Omni 1.2 Flash (Google AI) | `gemini-omni-1.2-flash` | `https://generativelanguage.googleapis.com` |
| `video` | Veo (Google AI) | `veo-3.1-generate-preview` | `https://generativelanguage.googleapis.com` |

For a temporary switch, set `VIMAX_IMAGE_MODEL` and `VIMAX_IMAGE_BASE_URL`, or `VIMAX_VIDEO_MODEL` and `VIMAX_VIDEO_BASE_URL`, before starting ViMax.

### Using Google Gemini directly

To use a Google AI Studio / Gemini API key directly without a third-party gateway, point `llm.base_url` at Gemini's OpenAI-compatible `/v1beta/openai/` endpoint and point `image`/`video` at `https://generativelanguage.googleapis.com`:

```yaml
llm:
  model_provider: openai
  model: gemini-2.5-flash
  base_url: https://generativelanguage.googleapis.com/v1beta/openai/

image:
  model: gemini-3.1-flash-image
  base_url: https://generativelanguage.googleapis.com

video:
  model: gemini-omni-1.2-flash
  base_url: https://generativelanguage.googleapis.com
```

- Set `VIMAX_LLM_API_KEY` (or `llm.api_key`); `image` and `video` automatically fall back to `llm.api_key` when omitted.
- When `base_url` contains `generativelanguage.googleapis.com`, ViMax routes `image` to `ImageGeneratorNanobananaGoogleAPI` and `video` to `VideoGeneratorOmniGoogleAPI` (via the Interactions API, or `VideoGeneratorVeoGoogleAPI` when `video.model` starts with `veo`).
- Gemini Omni video generation requires a `google-genai` version that includes Interactions API support.

### H3 Max video options

[H3 Max](https://openrouter.ai/minimax/hailuo-3-max) accepts text, a first frame, or first and last frames. It produces silent clips. ViMax defaults to 8 seconds at 768p; choose a whole number of seconds from 5 to 15 and either `480p` or `768p`. For a 5-second clip at 480p:

```bash
export VIMAX_OPENROUTER_VIDEO_DURATION=5
export VIMAX_OPENROUTER_VIDEO_RESOLUTION=480p
```

These variables apply to other OpenRouter video models too. Unset them when switching models to restore that model's defaults.

## Novel2Video and direct pipelines

Novel2Video also needs the `embedding` and `reranker` sections in the [template](../configs/agent.example.yaml). Use an OpenAI-compatible embedding endpoint (`embedding.model_provider: openai`) and a reranker whose base URL accepts `/rerank`. Provide their keys through `VIMAX_EMBEDDING_API_KEY` and `VIMAX_RERANKER_API_KEY` or the corresponding YAML fields.

The standalone entry scripts use [idea2video.yaml](../configs/idea2video.yaml) and [script2video.yaml](../configs/script2video.yaml) instead of the agent file. Configure their `chat_model`, `image_generator`, and `video_generator` entries in those files.

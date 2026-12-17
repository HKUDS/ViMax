# ViMax Web

**Chat to Video** uses the ViMax agent loop by default. **Code to Video** uses the [Pi SDK](https://docs.pi.dev/latest/sdk) with the same project files, chat history and Web event stream.

The runtime and production build support Node.js 18 or newer. For the Web test suite (`npm test`), use Node.js 22 LTS or newer supported by Vitest.

New workspaces use OpenRouter for chat, images, video, embeddings and reranking. Set your keys in Settings or the environment. An existing private configuration is not migrated.

## Code to Video

Use Node.js 22.19 or newer and run `npm ci --include=optional` in `web`. For local rendering, the server needs Linux with unprivileged user namespaces, Bubblewrap, util-linux, FFmpeg (including ffprobe), Bash, Python 3 and optionally g++ for C++17. On Ubuntu, the packages are `bubblewrap util-linux ffmpeg python3 g++`. The worker does not fall back to running generated code directly on the host.

1. Select **Code to Video** above the conversation. Choose an OpenAI-compatible chat model with vision and tool calling. For image generation, configure an image model that accepts references. No video API key is needed.
2. Upload assets with **+**, reuse existing project files, or ask Pi to create new ones. For example: “Use my two uploaded stills to make a six-second dissolve with a slow camera push. Render locally and check the frames. Do not generate new images.”
3. Open **Artifacts → Storyboard** to review the cast, references, and each shot alongside its description. **Story** shows the screenplay and any saved drafts. **Files** contains the movie and source code. Ask for changes in the same project.

Pi can use ViMax's planning tools as a starting point, revise or replace individual steps, or write the entire plan itself. Every film still has a screenplay, a cast list (empty for scenes without characters), references for visible characters, and a storyboard. Pi renders individual shots before assembling the final cut. Shots can combine model images, uploaded assets, and code. Without a keyframe, the storyboard shows a still from the clip.

Each image model call requests one image. Set `VIMAX_EXPERIMENTAL_MAX_IMAGES` to limit calls per turn (default `4`, `0` disables the image model). Code-generated images still work at zero. Chat, planning and image requests use the configured providers and can incur charges.

Pi saves its files under `experimental/`. Renderer programs run offline with the project mounted read-only. They can use `/tmp` for scratch space and write one PNG to `/out/image.png` or one MP4 to `/out/video.mp4`. Direct SVG rendering requires FFmpeg with librsvg. ViMax verifies each movie and returns metadata and three frames to Pi. The final movie is `experimental/final_video.mp4`; the standard workflow's files are unchanged.

## Workspace

Open **Artifacts** at the top right of the workspace. **Story** shows expandable narrative text, including the screenplay and any novel synopsis. In **Storyboard**, select a tile in the project overview to jump to its shot. The cast and their portraits follow the overview, then the shots from every scene in order. Dots mark a keyframe or clip currently being generated. **Files** includes project documents, uploads and renders. In **Chat to Video**, **Shot Graph** maps camera dependencies and selected frame references. Use the expand arrows for a full-window view.

The **Skills** switch in the composer enables optional [prompt skills](../integrations/README.md#prompt-skills) for future turns across workspace chats. Use the chevron to browse without enabling them.

Open a shot description or frame prompt and choose **Edit** to change its text. Saving does not start a render. **Regenerate** under a keyframe or clip replaces just that asset after generation succeeds; other shots and previously exported movies are unchanged.

From the `ViMax` repository root, create the private local agent configuration once:

```bash
cp configs/agent.example.yaml configs/agent.local.yaml
```

```bash
cd web
npm install
npm run dev
```

Or from the repository root:

```bash
./vimax web
```

The default address is `http://127.0.0.1:4173`. Override it with `VIMAX_WEB_HOST` and `VIMAX_WEB_PORT`.

One project can run a prompt at a time. While it plans or renders, you can browse other projects and play their videos. Return to the running project or reload the page to see its current progress without resending your prompt. Live progress is kept by the Web server; restarting the server is not the same as reloading the browser.

In the chat composer, **Models** changes the LLM, image model, or video model for the workspace between turns. Select a preset for the configured endpoint or enter a custom model ID. These changes use the same private configuration as Settings and do not change provider URLs or keys. An environment-controlled model is read-only here.

Use **+** to upload local files to the current project. While a turn is running, type a correction and press Enter to steer the same turn; Shift+Enter adds a line break. The agent uses the new instruction at its next decision point. A tool already running is not restarted. The pause button stops the local agent; it cannot recall a job already accepted by an external provider.

Next to **Models**, choose the aspect ratio for the project's keyframes and video clips. The choice is saved when you send a message. The menu lists formats shared by the image and video adapters; unlisted combinations keep the original 16:9 default. Once a project has rendered media, start a new project to use a different format. Character reference sheets keep their own layout.

Drag the inner edge of either sidebar to resize it. Each width is remembered in this browser. Double-click an edge to reset it, or focus it and use the arrow keys.

Production mode:

```bash
cd web
npm run build
cd ..
./vimax web start
```

Agent credentials continue to come from ViMax environment variables or `configs/agent.local.yaml`.

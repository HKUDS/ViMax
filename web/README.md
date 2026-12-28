# ViMax Web

The Web UI defaults to **Adaptive Mode**. Each mode has its own project list. Switching modes returns to the last project in that mode, with its own conversation, uploads and artifacts. New projects belong to the selected mode.

**Workflow Mode** uses the original ViMax agent loop. Adaptive and **Code to Video** use the [Pi SDK](https://docs.pi.dev/latest/sdk).

Use Node.js 22.19+ and `npm ci --include=optional` in `web` for Pi and the Web tests. Workflow Mode alone supports Node.js 18+.

For an authenticated HTTPS reverse proxy, set `VIMAX_WEB_ORIGIN` to the exact browser origin (for example, `https://vimax.example.org`). Leave it unset for localhost or SSH port forwarding. Origin checks do not replace authentication.

New workspaces use OpenRouter for chat, images, video, embeddings and reranking. Set your keys in Settings or the environment. An existing private configuration is not migrated.

## Adaptive Mode

Pi can use any part of the native ViMax workflow, revise its output, or skip it entirely. For an idea or script, `plan_narrative` saves a separate draft in **Artifacts → Story** with scene details in **Files**. It uses the chat model and does not change the active storyboard.

For an existing storyboard, `construct_camera_tree` analyzes one scene (for example, `scene_0`) without rerunning the script planner. Shots sharing a `cam_idx` use the same camera; shots without one get separate cameras. The suggested reference shots and missing visual details are saved in **Files**. Analysis never starts a transition or enforces a render order.

For visual references, `generate_character_views` costs one image per requested view. `generate_keyframe_candidates` generates two to four images in parallel and uses vision chat to select a winner. `derive_camera_view` can extract a still locally from an MP4 or spend one video submission to generate a transition from an authorized first frame. Local `detect_shot_boundaries` suggests cut times; it never confirms them.

For long fiction, upload a UTF-8 `.txt` or `.md` file (up to 8 MiB) and ask Pi to plan the adaptation. The optional `plan_novel` tool uses the configured chat, embedding and reranking services, which may incur charges. Open **Artifacts → Story** for the outline, synopsis and event drafts. The cast and detailed scene data are in **Files**. Planning does not replace the active screenplay or start a render. The same source and models reuse saved work.

Pi can request independent shots together. ViMax runs up to two at once per project. Set `VIMAX_ADAPTIVE_RENDER_CONCURRENCY` to 1 through 4 before starting the server (1 for serial execution). A multi-shot take reserves all its shots. If one task fails, successful shots remain available and pending video jobs with a saved job ID can be resumed without another submission.

Choose a chat model with vision and tool calling. For rendering, verification, and cutting clips, use the Linux sandbox described below. Both code-only and model-generated films need that sandbox for final assembly.

1. Use **+** to upload files. Type `@` to tag a project asset and optionally specify its role, such as identity, location, or camera movement. Tagging alone does not upload it to a model.
2. By default only tagged assets can be sent to media generators. Under **Project reference access**, enable **Allow agent-selected project references** to let Pi use additional materials for this turn.
3. Ask for a scene or a complete film. Pi can use existing media, code, or paid generation without a per-turn cap or separate approval. A single request for consecutive shots uses one video submission. Chat, planning, and visual inspection can also incur charges.
4. In **Artifacts → Storyboard**, review any shared original. Verify the shot count and order, then mark the actual cut times in seconds. A group is not selected until confirmed. Keep the original and request a smaller group or a single retake if the shots do not match.
5. Preview and switch versions, lock shots, or request a revision. **Assemble selected shots** rebuilds the final movie in storyboard order. Play it in **Files**. Resume a pending provider job before considering another paid request.

For example: “Make a local motion study of two cars overtaking. Save the preview separately. Use it to guide a wide shot and a cockpit view if my model supports motion references. Otherwise keep the motion in code.”

Use **Models** and **Settings** for provider configuration. The included [OpenRouter adapter](https://openrouter.ai/docs/guides/overview/multimodal/video-generation) distinguishes text, first/last frames, and subject references. The initial multi-shot reference path targets [HappyWan](https://openrouter.ai/alibaba/happywan). Image references can be inline. To enable HappyWan video and audio references, an operator must configure a trusted `VIMAX_ADAPTIVE_UPLOAD_URL`. It accepts HTTPS POSTs with raw media and its content type, optionally authenticated with `VIMAX_ADAPTIVE_UPLOAD_TOKEN` as a bearer token, and returns `{"url":"https://…"}`. Use temporary URLs accessible to the provider. No upload service is bundled. Unsupported inputs are rejected rather than converted to first frames.

Adaptive saves reusable previews in `adaptive/previs/`, immutable originals and confirmed intervals in `adaptive/takes/`, and the assembled cut in `adaptive/final_video.mp4`. Keep the project's `.adaptive/` metadata with the media when moving it.

## Code to Video

Use Node.js 22.19 or newer and run `npm ci --include=optional` in `web`. For local rendering, the server needs Linux with unprivileged user namespaces, Bubblewrap, util-linux, FFmpeg (including ffprobe), Bash, Python 3 and optionally g++ for C++17. On Ubuntu, the packages are `bubblewrap util-linux ffmpeg python3 g++`. The worker does not fall back to running generated code directly on the host.

1. Select **Code to Video** above the conversation. Choose an OpenAI-compatible chat model with vision and tool calling. For image generation, configure an image model that accepts references. No video API key is needed.
2. Upload assets with **+**, reuse existing project files, or ask Pi to create new ones. For example: “Use my two uploaded stills to make a six-second dissolve with a slow camera push. Render locally and check the frames. Do not generate new images.”
3. Open **Artifacts → Storyboard** to review the cast, references, and each shot alongside its description. **Story** shows the screenplay and any saved drafts. **Files** contains the movie and source code. Ask for changes in the same project.

Pi can use ViMax's planning tools as a starting point, revise or replace individual steps, or write the entire plan itself. Every film still has a screenplay, a cast list (empty for scenes without characters), references for visible characters, and a storyboard. Pi renders individual shots before assembling the final cut. Shots can combine model images, uploaded assets, and code. Without a keyframe, the storyboard shows a still from the clip.

Pi weighs creative intent, visual quality and cost when choosing between code, existing assets and generated images. It may use paid image generation without asking first. Set `VIMAX_EXPERIMENTAL_MAX_IMAGES` to cap calls per turn (default `4`, one image per call). Set it to `0` to disable the image model while keeping code-generated images available. Chat and planning requests may still incur charges.

Pi saves its files under `experimental/`. The final movie is `experimental/final_video.mp4`; the standard workflow's files are unchanged.

### Bash in both modes

Adaptive Mode and Code to Video use Pi's native `bash` tool with an offline Linux sandbox, not a host shell. Pi can inspect files, compile, debug and run installed programs. The project is read-only, `/tmp` is disposable and each command has a 180-second limit. Use `write_file` to keep source code. To publish a movie, Pi specifies a project-relative `path` on the Bash call and writes `/out/video.mp4` in that command. ViMax verifies the movie and returns sample frames. Use `render_image` for PNGs. Direct SVG rendering requires FFmpeg with librsvg.

## Workspace

Open **Artifacts** at the top right of the workspace. **Story** shows expandable narrative text, including the screenplay and any novel synopsis. In **Storyboard**, select a tile in the project overview to jump to its shot. The cast and their portraits follow the overview, then the shots from every scene in order. Dots mark a keyframe or clip currently being generated. **Files** includes project documents, uploads and renders. In **Workflow Mode**, **Shot Graph** maps camera dependencies and selected frame references. Use the expand arrows for a full-window view.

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

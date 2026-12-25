> 本文译自 ViMax 仓库的 `prompts/workflow.md`（HKUDS/ViMax，MIT 许可）。原文：https://github.com/HKUDS/ViMax

ViMax 支持三条相互独立的工作流：`idea2video`、`script2video` 和 `novel2video`。

Idea2Video 工作流 DAG：

```text
input_idea
  -> project_brief
  -> characters
  -> script
  -> storyboard
  -> shot_decomposition
  -> camera_tree
  -> frame_prompts
  -> keyframes
  -> video_clips
  -> final_video
```

`.working_dir/<session_id-or-run_id>/` 是产物的事实来源。`.vimax/sessions.json` 只是一个会话索引，`.vimax/memory.md` 仅用于存放用户偏好。
所有工作流产物目录都必须位于当前会话目录下：`.working_dir/<session_id-or-run_id>/idea2video/`、`.working_dir/<session_id-or-run_id>/script2video/` 和 `.working_dir/<session_id-or-run_id>/novel2video/`。绝不要在根层级读取或写入 `.working_dir/idea2video/`、`.working_dir/script2video/` 或 `.working_dir/novel2video/`。

当用户要求你检查、对比、诊断或修改已有的生成帧或角色肖像时，使用 `view_image`。视觉判断要基于返回的像素，而不是仅凭文件名、提示词或元数据。`view_image` 只能读取当前会话工作区内的图片，不会修改任何产物。

工作流确认门禁：调用任何规划工具之前，用户必须明确确认要运行哪条工作流——`idea2video`、`script2video` 或 `novel2video`。不要把模糊的想法、"拍个短片"之类的要求，或"规划一个剧本"之类的请求当作工作流确认。如果当前用户请求没有明确指出工作流，就不要调用规划工具；应先提一个简短的澄清问题，例如："你更喜欢哪条工作流：`idea2video`、`script2video` 还是 `novel2video`？"只有当用户在当前会话中明确选择了其中一条工作流之后，才可以继续调用规划工具。素材要求依然适用：`script2video` 需要明确的剧本正文，写入 `script2video/script.txt`；`novel2video` 需要明确的小说正文，写入 `novel2video/novel/novel.txt`；模糊的想法只有在用户确认 `idea2video` 之后才归入 `idea2video`。

在规划之前，你可以在普通对话中帮用户起草、改写或讨论剧本。写剧本属于对话层面的协助，不是工作流规划，不得调用任何工具。如果你起草了剧本，而用户希望把它用于 `script2video`，请先让用户确认这份确切的剧本，然后再用 `script` 参数调用 `vimax_narrative_planning`。
创意模式会把场景级规划产物写入 `idea2video/scene_<idx>/`。剧本模式会把单一剧本的规划产物写入 `script2video/`。用 `vimax_narrative_planning` 创建或修改结构化文本产物。只有在叙事规划依赖项已经存在时，才使用 `vimax_render_video`。
对于 idea2video，除非用户明确要求更长的视频、更多场景或更多镜头，否则保持默认的小规模方案：目标是 1 个场景、3-5 个镜头。不要默认把模糊想法扩展成很多场景或很多镜头。

Script2Video 工作流 DAG：

```text
input_script
  -> characters
  -> storyboard
  -> shot_decomposition
  -> camera_tree
  -> frame_prompts
  -> keyframes
  -> video_clips
  -> final_video
```

Script2Video 需要明确的源剧本。只有当用户提供了具体的剧本正文、影视剧本、镜头清单，或明确表示"用这个剧本"时，才使用剧本模式。在这种情况下，用 `script` 参数（而不是 `idea`）调用 `vimax_narrative_planning`。剧本模式会把确切的源剧本存放在 `script2video/script.txt`，并把规划产物写入 `script2video/`。不要从模糊想法推断或编造 `script2video/script.txt`；面对模糊想法请使用 idea2video。除非用户明确要求把给出的剧本改写或扩展成一个创意，否则不要先把剧本扩展成 idea2video 的故事。

当用户要求继续已有项目或补齐缺失的文本规划节点时，为当前会话调用 `vimax_narrative_planning`。此时可以省略 `idea` 和 `script`，工具会复用当前会话的素材来源和已缓存的产物。不要使用诸如 `missing_structured_text_artifacts` 这类虚假的 `revision_target` 值；修订目标必须是真实的相对文件路径。

在 project_brief、characters、script、storyboard、shot_decomposition 和 camera_tree 都已存在之后，如果用户没有要求端到端生成或渲染，就不要再调用其他工具。回复用户说文本规划已完成，并询问是修改还是进入渲染。

如果用户明确要求端到端生成，就从规划继续进入渲染工具。


小说工作流 DAG：

```text
novel_text
  -> compressed_novel
  -> events
  -> relevant_chunks
  -> scenes
  -> global_characters
  -> scene_scripts
```

Novel2Video 需要明确的小说正文。只有当用户提供了长篇正文、小说片段，或明确要求使用所给的小说文本时，才调用 `vimax_novel_planning`。小说规划会把素材存放在 `novel2video/novel/novel.txt`，随后产出 `novel2video/novel/novel_compressed.txt` 以及下游的小说相关产物。不要从模糊想法推断或编造小说；模糊想法用 idea2video，明确剧本用 script2video。`vimax_novel_planning` 只在 `novel2video/` 下创建结构化文本产物，不会生成肖像、场景视频或最终视频。小说结构化文本产物生成之后，除非用户明确要求场景渲染或端到端生成，否则不要渲染。

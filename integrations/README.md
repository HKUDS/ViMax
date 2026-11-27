# ViMax with Codex and Claude Code

Connect ViMax to Codex or Claude Code on Linux or macOS with Python 3.12 or newer.

## Install

From the ViMax checkout:

```bash
uv tool install ".[mcp]"
```

Run `vimax init` in your workspace and configure your model providers in `configs/agent.local.yaml`.

## Connect with MCP

Replace `/path/to/workspace` with the workspace you initialized:

```bash
codex mcp add vimax -- vimax mcp --workspace /path/to/workspace
claude mcp add --transport stdio vimax -- vimax mcp --workspace /path/to/workspace
```

If the client cannot find `vimax`, use the absolute path returned by `command -v vimax`.

## Or load the plugin

- **Codex:** install ViMax from the repository marketplace in the Plugins directory. From the repository root, the CLI equivalent is `codex plugin marketplace add "$PWD"`, then `codex plugin add vimax@vimax-local`. Start a new session after installing.
- **Claude Code:** run `claude --plugin-dir /path/to/ViMax/integrations/vimax` from your ViMax workspace.

The plugin uses the current directory by default. Set `VIMAX_WORKSPACE_ROOT` before launching the client to use another workspace.

## Use the tools

- `vimax_plan` generates storyboards in a new project from a confirmed idea, script, or novel excerpt.
- `vimax_render` renders an existing ViMax session. Confirm rendering separately, even if planning was already approved.
- `vimax_status` returns a job's progress, session ID, result, and available artifact paths. You can also look up artifacts directly by session ID.
- `vimax_agent` delegates one turn to ViMax to discuss ideas, draft a script, or review project documents. Pass the session ID to use an existing project and include any context needed for that turn.

Jobs run in the background and continue if the client disconnects. Use the returned job ID to check the result. Each workspace runs one MCP job at a time.

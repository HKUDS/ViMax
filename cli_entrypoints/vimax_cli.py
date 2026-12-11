"""Entry point for the installed ViMax application."""

import argparse
import os
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP = ROOT / "vimax_package" / "app"
if not APP.is_dir():
    APP = ROOT.parent


def init_workspace(workspace: Path) -> None:
    config = workspace / "configs" / "agent.local.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    example = (APP / "configs" / "agent.example.yaml").read_bytes()
    try:
        fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"Using existing {config}")
        return
    with os.fdopen(fd, "wb") as stream:
        stream.write(example)
    print(f"Created {config}")


def npm_command() -> str:
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("Install Node.js and npm to use the ViMax TUI or Web UI.")
    return npm


def client_path(workspace: Path, client: str) -> Path:
    return workspace / ".vimax" / "clients" / version("vimax") / ("ui" if client == "tui" else "web")


def install_client(workspace: Path, client: str) -> None:
    npm = npm_command()
    destination = client_path(workspace, client)
    shutil.copytree(
        APP / destination.name,
        destination,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("node_modules", "dist"),
    )
    subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=destination, check=True)
    if client == "web":
        subprocess.run([npm, "run", "build"], cwd=destination, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(prog="vimax")
    parser.add_argument("--version", action="version", version=f"ViMax {version('vimax')}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create the workspace's provider configuration")
    setup = commands.add_parser("ui-install", help="Install the Node.js dependencies for a client")
    setup.add_argument("client", choices=("tui", "web"))
    commands.add_parser("agent", add_help=False, help="Run the Python agent")
    commands.add_parser("cli", add_help=False, help="Plan, render, inspect jobs or delegate a turn using JSON")
    mcp = commands.add_parser("mcp", help="Serve ViMax tools over local MCP stdio")
    mcp.add_argument("--workspace", type=Path, default=None, help="ViMax workspace (defaults to VIMAX_WORKSPACE_ROOT or the current directory)")
    commands.add_parser("tui", add_help=False, help="Run the terminal UI")
    commands.add_parser("web", help="Serve the built Web UI")
    args, extra = parser.parse_known_args()
    if extra and args.command not in ("agent", "tui", "cli"):
        parser.error(f"unrecognized arguments: {' '.join(extra)}")

    workspace = Path.cwd()
    try:
        if args.command == "init":
            init_workspace(workspace)
        elif args.command == "ui-install":
            install_client(workspace, args.client)
        elif args.command == "cli":
            return subprocess.call([sys.executable, str(APP / "main_cli.py"), *extra])
        elif args.command == "agent":
            return subprocess.call([sys.executable, str(APP / "main_agent.py"), *extra])
        elif args.command == "mcp":
            workspace = args.workspace or Path(os.environ.get("VIMAX_WORKSPACE_ROOT", "."))
            return subprocess.call([sys.executable, str(APP / "main_mcp.py")], cwd=workspace.resolve())
        else:
            destination = client_path(workspace, args.command)
            if args.command == "tui" and extra[:1] in (["-h"], ["--help"]):
                print("Usage: vimax tui [new | resume [SESSION_ID] | --new-session | --session SESSION_ID]")
                return 0
            marker = destination / ("node_modules/tsx/package.json" if args.command == "tui" else "dist/index.html")
            if not marker.is_file():
                raise RuntimeError(f"Run 'vimax ui-install {args.command}' in this workspace first.")
            env = {
                **os.environ,
                "VIMAX_WORKSPACE_ROOT": str(workspace),
                "VIMAX_AGENT_ENTRY": str(APP / "main_agent.py"),
                "VIMAX_LOGO_PATH": str(APP / "assets" / "vimax.png"),
                "VIMAX_PYTHON_CMD": sys.executable,
            }
            command = [npm_command(), "run", "start"]
            if args.command == "tui":
                if extra[:1] == ["new"]:
                    extra[0] = "--new-session"
                elif extra[:1] in (["resume"], ["old"]):
                    extra = extra[1:]
                    if extra and not extra[0].startswith("-"):
                        extra.insert(0, "--session")
                command = [npm_command(), "run", "tui", "--", *extra]
            return subprocess.call(command, cwd=destination, env=env)
    except subprocess.CalledProcessError as exc:
        return exc.returncode
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"vimax: {exc}\n")
    except KeyboardInterrupt:
        return 130
    return 0

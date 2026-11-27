from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent_runtime.mcp_jobs import MCPJobs, run_worker


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve ViMax over MCP stdio.")
    parser.add_argument("--worker", metavar="JOB_ID", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        jobs = MCPJobs(Path.cwd(), worker_entry=Path(__file__).resolve())
    except RuntimeError as exc:
        parser.exit(1, f"vimax mcp: {exc}\n")
    if args.worker:
        return run_worker(jobs, args.worker, json.load(sys.stdin))
    try:
        from agent_runtime.mcp_server import build_server
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        parser.exit(1, 'vimax mcp: install the MCP extra, e.g. uv tool install "vimax[mcp]".\n')
    build_server(jobs).run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

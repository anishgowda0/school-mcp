"""Build dist/school-mcp.mcpb, a one-click Claude Desktop extension.

Uses the MCPB "uv" runtime: Claude Desktop installs Python and the dependencies from
pyproject.toml itself, so the bundle only carries the source. The login browser is
found or fetched at first login (auth._open_profile).

    python scripts/build_mcpb.py          # needs Node.js (uses npx @anthropic-ai/mcpb)
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "build" / "mcpb"
OUT = ROOT / "dist" / "school-mcp.mcpb"


def tool_list() -> list[dict]:
    sys.path.insert(0, str(ROOT / "src"))
    from school_mcp.server import mcp  # noqa: E402

    tools = asyncio.run(mcp.list_tools())
    return [{"name": t.name, "description": (t.description or "").strip().split("\n")[0]} for t in tools]


def main() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if STAGE.exists():
        shutil.rmtree(STAGE)
    (STAGE / "src").mkdir(parents=True)
    shutil.copytree(ROOT / "src" / "school_mcp", STAGE / "src" / "school_mcp",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(ROOT / name, STAGE / name)
    icon = ROOT / "assets" / "icon.png"
    if icon.exists():
        shutil.copy2(icon, STAGE / "icon.png")

    manifest = {
        "manifest_version": "0.4",
        "name": "school-mcp",
        "display_name": "School (Purdue)",
        "version": project["version"],
        "description": "Purdue in one chat: Brightspace, Gradescope, myPurdue, myPurduePlan and BoilerClasses. "
                       "Logs in with your own browser.",
        "long_description": "Ask Claude \"what's due this week?\", \"what do I still need to graduate?\", \"plan my "
                            "last three semesters\" or \"who should I take STAT 301 with?\". Uses your own Purdue "
                            "login in a browser window (with Duo), no API keys. Submissions always show a preview "
                            "you approve first, and nothing can register you or change your record. A student "
                            "project, not affiliated with Purdue.",
        "author": {"name": "Anish Gowda", "url": "https://github.com/anishgowda0"},
        "repository": {"type": "git", "url": "https://github.com/anishgowda0/school-mcp"},
        "homepage": "https://github.com/anishgowda0/school-mcp",
        "support": "https://github.com/anishgowda0/school-mcp/issues",
        "server": {
            "type": "uv",
            "entry_point": "src/school_mcp/server.py",
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", "school-mcp"],
                "env": {"BRIGHTSPACE_HOST": "${user_config.brightspace_host}"},
            },
        },
        "user_config": {
            "brightspace_host": {
                "type": "string",
                "title": "Brightspace address",
                "description": "Leave this as is at Purdue. Other schools: your Brightspace URL "
                               "(the myPurdue and BoilerClasses tools turn off).",
                "default": "https://purdue.brightspace.com",
                "required": True,
            }
        },
        "tools": tool_list(),
        "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"python": ">=3.10"}},
        "keywords": ["purdue", "mypurdue", "mypurdueplan", "boilerclasses", "brightspace", "gradescope", "students",
                     "degree audit", "grades"],
        "license": "MIT",
    }
    if icon.exists():
        manifest["icon"] = "icon.png"
    (STAGE / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    OUT.parent.mkdir(exist_ok=True)
    npx = shutil.which("npx") or "npx"
    subprocess.run([npx, "-y", "@anthropic-ai/mcpb", "validate", str(STAGE / "manifest.json")], check=True)
    subprocess.run([npx, "-y", "@anthropic-ai/mcpb", "pack", str(STAGE), str(OUT)], check=True)
    print(f"built {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()

"""BilgeDive komut satırı (CLI) giriş noktası."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from bilgedive import __version__
from bilgedive.dev_bridge.github_bridge import GitHubBridge


def cmd_doctor(workspace: Path) -> int:
    gh_status = GitHubBridge(workspace).status()
    report = {
        "bilgedive_version": __version__,
        "workspace": str(workspace),
        "tools": {
            name: bool(shutil.which(name))
            for name in ("ollama", "git", "gh", "node", "npx", "deskdive")
        },
        "git": {
            "is_repo": gh_status.is_git_repo,
            "branch": gh_status.branch,
            "dirty": gh_status.dirty,
            "remotes": gh_status.remotes or [],
        },
        "github_cli": {
            "installed": gh_status.gh_installed,
            "authenticated": gh_status.gh_authenticated,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="BilgeDive CLI")
    sub = parser.add_subparsers(dest="command")
    doc = sub.add_parser("doctor", help="Ortam, Git/GitHub ve araç sağlık kontrolü")
    doc.add_argument("--workspace", type=Path, default=Path.cwd())

    args = parser.parse_args(argv)
    if args.command == "doctor":
        sys.exit(cmd_doctor(args.workspace))
    parser.print_help()
    sys.exit(0)


if __name__ == "__main__":
    main()

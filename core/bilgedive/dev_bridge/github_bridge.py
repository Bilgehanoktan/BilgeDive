"""BilgeDive Git ve GitHub CLI (gh) köprüsü — salt okunur keşif ve onaylı yazma altyapısı."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class GitRepoStatus:
    is_git_repo: bool
    branch: str = ""
    dirty: bool = False
    remotes: list[str] | None = None
    gh_installed: bool = False
    gh_authenticated: bool = False


class GitHubBridge:
    """Yerel git deposu ve GitHub CLI (gh) etkileşimlerini standartlaştırır.

    Güvenlik: Token okumaz/yazmaz; mevcut Windows keyring üzerindeki `gh` oturumunu kullanır.
    Dışa etkili işlemler (`push`, `create_issue`, `create_pr`) çağrılmadan önce PolicyEngine'den geçmelidir.
    """

    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path)

    def _run(self, cmd: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            cwd=str(self.repo_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    def status(self) -> GitRepoStatus:
        gh_path = shutil.which("gh")
        gh_auth = False
        if gh_path:
            res_auth = self._run([gh_path, "auth", "status"])
            gh_auth = res_auth.returncode == 0

        if not (self.repo_path / ".git").exists():
            return GitRepoStatus(
                is_git_repo=False,
                remotes=[],
                gh_installed=bool(gh_path),
                gh_authenticated=gh_auth,
            )

        branch_res = self._run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        porcelain_res = self._run(["git", "status", "--porcelain"])
        remotes_res = self._run(["git", "remote"])

        remotes = [r.strip() for r in remotes_res.stdout.splitlines() if r.strip()]
        return GitRepoStatus(
            is_git_repo=True,
            branch=branch_res.stdout.strip(),
            dirty=bool(porcelain_res.stdout.strip()),
            remotes=remotes,
            gh_installed=bool(gh_path),
            gh_authenticated=gh_auth,
        )

    def list_issues(self, limit: int = 10) -> list[dict[str, Any]]:
        res = self._run(
            ["gh", "issue", "list", "--limit", str(limit), "--json", "number,title,state,url"]
        )
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "gh issue list başarısız")
        return json.loads(res.stdout or "[]")

    def list_prs(self, limit: int = 10) -> list[dict[str, Any]]:
        res = self._run(
            ["gh", "pr", "list", "--limit", str(limit), "--json", "number,title,state,url"]
        )
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "gh pr list başarısız")
        return json.loads(res.stdout or "[]")

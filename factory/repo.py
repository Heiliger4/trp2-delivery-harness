"""A home per product: a git repository with issues, written under the harness's own identity.

Locally the repository lives in products/<product_id>. If HARNESS_GITHUB_TOKEN is set (a GitHub App
installation token or a bot account's token, never a person's), the harness creates the repository and
its issues on GitHub and pushes. In the sandbox it pushes to SIMHOURS_GIT_REMOTE. Without either, issues
are kept in ISSUES.md / .harness/issues.json inside the repository, still numbered and named by commits.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess

import httpx

from .config import BOT_EMAIL, BOT_NAME, GIT_REMOTE, GITHUB_OWNER, GITHUB_TOKEN, PRODUCTS

ENV = {**os.environ, "GIT_AUTHOR_NAME": BOT_NAME, "GIT_AUTHOR_EMAIL": BOT_EMAIL,
       "GIT_COMMITTER_NAME": BOT_NAME, "GIT_COMMITTER_EMAIL": BOT_EMAIL, "GIT_TERMINAL_PROMPT": "0"}


def git(path: pathlib.Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=path, env=ENV, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {p.stderr.strip()[:500]}")
    return p.stdout.strip()


class ProductRepo:
    def __init__(self, product_id: str):
        self.product_id = product_id
        self.path = PRODUCTS / product_id
        self.url = ""
        self.gh_repo = ""

    def ensure(self, description: str = "") -> "ProductRepo":
        if not (self.path / ".git").exists():
            self.path.mkdir(parents=True, exist_ok=True)
            git(self.path, "init", "-q", "-b", "main")
            (self.path / ".harness").mkdir(exist_ok=True)
            (self.path / ".harness" / "issues.json").write_text("[]")
        if GITHUB_TOKEN and GITHUB_OWNER and not self.gh_repo:
            self._github_create(description)
        elif GIT_REMOTE and not self.url:
            remote = GIT_REMOTE.rstrip("/")
            if "{product}" in remote:
                self.url = remote.replace("{product}", self.product_id)
            elif remote.endswith(".git"):
                self.url = remote
            else:
                self.url = f"{remote}/{self.product_id}.git"
            git(self.path, "remote", "remove", "origin", check=False)
            git(self.path, "remote", "add", "origin", self.url)
        return self

    # ------------------------------------------------------------ issues
    def _issues(self) -> list:
        return json.loads((self.path / ".harness" / "issues.json").read_text())

    def open_issue(self, title: str, body: str, labels: list[str] | None = None) -> int:
        issues = self._issues()
        number = len(issues) + 1
        url = ""
        if self.gh_repo:
            try:
                r = httpx.post(f"https://api.github.com/repos/{self.gh_repo}/issues", headers=self._gh_headers(),
                               json={"title": title, "body": body, "labels": labels or []}, timeout=20)
                r.raise_for_status()
                number, url = r.json()["number"], r.json()["html_url"]
            except Exception as e:  # keep the local record either way
                body += f"\n\n(GitHub issue creation failed: {e!r})"
        issues.append({"number": number, "title": title, "body": body, "labels": labels or [], "state": "open", "url": url})
        (self.path / ".harness" / "issues.json").write_text(json.dumps(issues, indent=1))
        self._write_issues_md(issues)
        return number

    def close_issue(self, number: int, comment: str = "") -> None:
        issues = self._issues()
        for i in issues:
            if i["number"] == number:
                i["state"] = "closed"
                i["closed_by"] = comment
        (self.path / ".harness" / "issues.json").write_text(json.dumps(issues, indent=1))
        self._write_issues_md(issues)
        if self.gh_repo:
            try:
                if comment:
                    httpx.post(f"https://api.github.com/repos/{self.gh_repo}/issues/{number}/comments", headers=self._gh_headers(),
                               json={"body": comment}, timeout=20)
                httpx.patch(f"https://api.github.com/repos/{self.gh_repo}/issues/{number}", headers=self._gh_headers(),
                            json={"state": "closed"}, timeout=20)
            except Exception:
                pass

    def _write_issues_md(self, issues):
        lines = ["# Issues", "", "Opened and closed by the delivery harness. Each commit names its issue and run.", ""]
        for i in issues:
            lines.append(f"## #{i['number']} {i['title']} [{i['state']}]")
            lines.append("")
            lines.append(i["body"])
            lines.append("")
        (self.path / "ISSUES.md").write_text("\n".join(lines))

    # ------------------------------------------------------------ commits
    def commit(self, message: str, issue: int, run_id: str, stage_run_id: str = "") -> str:
        git(self.path, "add", "-A")
        msg = f"{message}\n\nIssue: #{issue}\nRun: {run_id}\n" + (f"Stage-run: {stage_run_id}\n" if stage_run_id else "")
        git(self.path, "commit", "-q", "--allow-empty", "-m", msg)
        sha = git(self.path, "rev-parse", "HEAD")
        return sha

    def tag(self, version: str) -> None:
        git(self.path, "tag", "-f", f"v{version}")

    def push(self) -> str:
        if not self.url:
            return "local-only"
        try:
            if GIT_REMOTE and not GITHUB_TOKEN and "{product}" not in GIT_REMOTE and GIT_REMOTE.rstrip("/").endswith(".git"):
                # one shared remote: each product on its own branch, tags prefixed with the product id
                tags = [t for t in git(self.path, "tag", "--list", "v*").split() if t]
                git(self.path, "push", "-q", "-f", "origin", f"main:refs/heads/{self.product_id}",
                    *[f"refs/tags/{t}:refs/tags/{self.product_id}-{t}" for t in tags])
            else:
                git(self.path, "push", "-q", "-f", "-u", "origin", "main", "--tags")
            return "pushed"
        except Exception as e:
            return f"push failed: {e}"[:300]

    def export(self, ref: str, dest: pathlib.Path) -> None:
        """An immutable copy of one commit, which is what a deployed version runs."""
        dest.mkdir(parents=True, exist_ok=True)
        p1 = subprocess.Popen(["git", "archive", ref], cwd=self.path, stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", str(dest)], stdin=p1.stdout, check=True)
        p1.wait()

    # ------------------------------------------------------------ GitHub
    def _gh_headers(self):
        return {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}

    def _github_create(self, description: str):
        name = self.product_id
        try:
            r = httpx.get(f"https://api.github.com/repos/{GITHUB_OWNER}/{name}", headers=self._gh_headers(), timeout=20)
            if r.status_code == 404:
                me = httpx.get("https://api.github.com/user", headers=self._gh_headers(), timeout=20)
                is_user = me.status_code == 200 and me.json().get("login", "").lower() == GITHUB_OWNER.lower()
                url = "https://api.github.com/user/repos" if is_user else f"https://api.github.com/orgs/{GITHUB_OWNER}/repos"
                r = httpx.post(url, headers=self._gh_headers(), timeout=20,
                               json={"name": name, "description": description[:300], "private": False, "has_issues": True})
                r.raise_for_status()
            self.gh_repo = f"{GITHUB_OWNER}/{name}"
            self.url = f"https://github.com/{self.gh_repo}"
            push_url = f"https://x-access-token:{GITHUB_TOKEN}@github.com/{self.gh_repo}.git"
            git(self.path, "remote", "remove", "origin", check=False)
            git(self.path, "remote", "add", "origin", push_url)
        except Exception as e:
            self.gh_repo = ""
            self.url = ""
            (self.path / ".harness" / "github_error.txt").write_text(repr(e))

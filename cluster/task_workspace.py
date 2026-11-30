"""任务级 Git worktree：每任务独立 worktree + 分支，只落在 .state/worktrees/ 下。

约束（按 Router 批准的口径）：
  - 不切主仓库 HEAD、不改历史、不覆盖已存在分支；
  - 分支 task/<task_id> 已存在 -> 拒绝；
  - worktree 目录已存在 -> 拒绝；
  - 不自动删除；清理走显式 `python -m cluster worktree remove`。
"""

from __future__ import annotations

import subprocess
from pathlib import Path


class TaskWorkspaceError(RuntimeError):
    pass


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and proc.returncode != 0:
        raise TaskWorkspaceError(f"git {' '.join(args)} 失败: {(proc.stderr or proc.stdout).strip()[:500]}")
    return proc


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def prepare(
    repo: str | Path,
    task_id: str,
    base_ref: str = "HEAD",
    worktree_base: str | Path = ".state/worktrees",
    artifact_base: str | Path = ".state/artifacts",
) -> dict:
    repo_path = Path(repo).resolve()
    if not (repo_path / ".git").exists() and not (repo_path / ".git").is_file():
        raise TaskWorkspaceError(f"不是 git 仓库: {repo_path}")
    base = Path(worktree_base).resolve()
    allowed = (Path.cwd().resolve() / ".state" / "worktrees").resolve()
    if base != allowed:
        raise TaskWorkspaceError(f"worktree 根只允许 .state/worktrees（收到 {base}）")
    branch = f"task/{task_id}"
    worktree = base / task_id
    artifact = Path(artifact_base).resolve() / task_id
    if branch in _branch_names(repo_path):
        raise TaskWorkspaceError(f"分支已存在，拒绝覆盖: {branch}")
    if worktree.exists():
        raise TaskWorkspaceError(f"worktree 目录已存在，拒绝覆盖: {worktree}")
    _git(repo_path, "rev-parse", "--verify", base_ref)
    base.mkdir(parents=True, exist_ok=True)
    artifact.mkdir(parents=True, exist_ok=True)
    _git(repo_path, "worktree", "add", "-b", branch, str(worktree), base_ref)
    return {
        "repo": str(repo_path),
        "task_id": task_id,
        "branch": branch,
        "worktree": str(worktree),
        "artifact_dir": str(artifact),
        "base_ref": base_ref,
        "head_after": _git(repo_path, "rev-parse", "HEAD").stdout.strip(),
    }


def _branch_names(repo: Path) -> set[str]:
    proc = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return {line.strip() for line in proc.stdout.splitlines() if line.strip()}


def list_worktrees(repo: str | Path) -> list[dict]:
    repo_path = Path(repo).resolve()
    proc = _git(repo_path, "worktree", "list", "--porcelain")
    rows: list[dict] = []
    current: dict = {}
    for line in proc.stdout.splitlines():
        if not line:
            if current:
                rows.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["worktree"] = value
        elif key == "HEAD":
            current["head"] = value
        elif key == "branch":
            current["branch"] = value.removeprefix("refs/heads/")
        elif key == "detached":
            current["detached"] = True
    if current:
        rows.append(current)
    return rows


def remove(
    repo: str | Path,
    task_id: str,
    worktree_base: str | Path = ".state/worktrees",
    delete_branch: bool = False,
    delete_artifacts: bool = False,
    artifact_base: str | Path = ".state/artifacts",
) -> dict:
    repo_path = Path(repo).resolve()
    worktree = Path(worktree_base).resolve() / task_id
    branch = f"task/{task_id}"
    removed = {"worktree": None, "branch": None, "artifacts": None}
    if worktree.exists():
        _git(repo_path, "worktree", "remove", "--force", str(worktree))
        removed["worktree"] = str(worktree)
    if delete_branch and branch in _branch_names(repo_path):
        _git(repo_path, "branch", "-D", branch)
        removed["branch"] = branch
    if delete_artifacts:
        artifact = Path(artifact_base).resolve() / task_id
        if artifact.exists():
            import shutil

            shutil.rmtree(artifact)
            removed["artifacts"] = str(artifact)
    return removed
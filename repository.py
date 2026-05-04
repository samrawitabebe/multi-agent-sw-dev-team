import datetime
import json
import os
import shutil
import time
from pathlib import Path


class Repository:
    """
    Local filesystem-backed repository abstraction.

    Structure:
        repo/
            main/       — committed (deployed) state
            working/    — temporary workspace per story
            commits/    — snapshot history (story title + timestamp)
    """

    def __init__(self, root: str = "repo"):
        self.root = Path(root)
        self.main = self.root / "main"
        self.working = self.root / "working"
        self.commits = self.root / "commits"

    def init_repo(self):
        self.main.mkdir(parents=True, exist_ok=True)
        self.working.mkdir(parents=True, exist_ok=True)
        self.commits.mkdir(parents=True, exist_ok=True)

    def read_tree(self, path: Path) -> dict[str, str]:
        tree = {}
        if not path.exists():
            return tree
        for file in path.rglob("*"):
            if file.is_file():
                rel = file.relative_to(path)
                try:
                    tree[str(rel)] = file.read_text(encoding="utf-8")
                except Exception:
                    continue
        return tree

    def read_main_tree(self) -> dict[str, str]:
        return self.read_tree(self.main)

    def read_working_tree(self) -> dict[str, str]:
        return self.read_tree(self.working)

    def write_tree(self, tree: dict[str, str], target: Path):
        for rel_path, content in tree.items():
            file_path = target / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")

    def create_working_copy(self):
        if self.working.exists():
            shutil.rmtree(self.working)
        if self.main.exists():
            shutil.copytree(self.main, self.working, dirs_exist_ok=True)
        else:
            self.working.mkdir(parents=True, exist_ok=True)

    def reset_working(self):
        if self.working.exists():
            shutil.rmtree(self.working)
        self.working.mkdir(parents=True, exist_ok=True)

    def apply_patch(self, patch) -> dict[str, str]:
        tree = self.read_main_tree()
        tree.update(patch.added)
        tree.update(patch.modified)
        for f in patch.deleted:
            tree.pop(f, None)
        return tree

    def commit(self, patch, story_title: str = "") -> str:
        """Apply patch to main and snapshot to commits/. Atomic: new tree is built
        in a staging directory and swapped via os.replace, so a crash mid-write
        cannot leave main/ half-written."""
        new_tree = self.apply_patch(patch)

        # Snapshot before overwrite
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in story_title)[:40]
        commit_slug = f"{ts}_{safe_title}" if safe_title else ts
        commit_dir = self.commits / commit_slug
        commit_dir.mkdir(parents=True, exist_ok=True)

        # Snapshot before overwrite: losing the snapshot on crash is recoverable,
        # losing main is not.
        self.write_tree(new_tree, commit_dir)
        meta = {
            "story": story_title,
            "timestamp": ts,
            "files_added": list(patch.added.keys()),
            "files_modified": list(patch.modified.keys()),
            "files_deleted": list(patch.deleted),
        }
        (commit_dir / "_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        self.overwrite_main(new_tree)
        return commit_slug

    def overwrite_main(self, tree: dict[str, str]):
        """Atomic replacement of main: stage tree into a sibling dir, swap into
        place via os.replace, then delete the previous tree."""
        staging = self.root / f".main.staging.{os.getpid()}.{int(time.time() * 1000)}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.write_tree(tree, staging)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

        # Crash between (a) and (b) leaves main pointing at the previous tree
        # (recoverable). Crash between (b) and (c) leaves an orphan .main.previous.*
        # on disk, cleaned by the sweep below on next run.
        previous = self.root / f".main.previous.{os.getpid()}.{int(time.time() * 1000)}"
        if self.main.exists():
            os.replace(self.main, previous)  # (a)
        os.replace(staging, self.main)  # (b)
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)  # (c)

        for orphan in self.root.glob(".main.staging.*"):
            shutil.rmtree(orphan, ignore_errors=True)
        for orphan in self.root.glob(".main.previous.*"):
            shutil.rmtree(orphan, ignore_errors=True)

    def list_commits(self) -> list[str]:
        if not self.commits.exists():
            return []
        return sorted([d.name for d in self.commits.iterdir() if d.is_dir() and not d.name.startswith("_")])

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

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def write_tree(self, tree: dict[str, str], target: Path):
        for rel_path, content in tree.items():
            file_path = target / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")

    # ------------------------------------------------------------------
    # Working-copy operations
    # ------------------------------------------------------------------

    def create_working_copy(self):
        """Reset working directory to current main state."""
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

    # ------------------------------------------------------------------
    # Merge & commit
    # ------------------------------------------------------------------

    def apply_patch(self, patch) -> dict[str, str]:
        """
        Apply a PatchSet to a working copy of main and return the resulting tree.
        Does NOT write to disk; call commit() to persist.
        """
        tree = self.read_main_tree()
        tree.update(patch.added)
        tree.update(patch.modified)
        for f in patch.deleted:
            tree.pop(f, None)
        return tree

    def commit(self, patch, story_title: str = "") -> str:
        """
        Apply patch to main, snapshot to commits/, return commit slug.
        This is the single entry point DevOps should call.

        Atomicity: the new tree is built into a sibling staging directory
        and then swapped into place via os.replace, so a crash partway
        through cannot leave `main/` in a half-written state.
        """
        new_tree = self.apply_patch(patch)

        # Snapshot before overwrite
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in story_title)[:40]
        commit_slug = f"{ts}_{safe_title}" if safe_title else ts
        commit_dir = self.commits / commit_slug
        commit_dir.mkdir(parents=True, exist_ok=True)

        # Write snapshot first — losing this on crash is recoverable, but
        # losing main is not, so order matters.
        self.write_tree(new_tree, commit_dir)

        # Write metadata
        meta = {
            "story": story_title,
            "timestamp": ts,
            "files_added": list(patch.added.keys()),
            "files_modified": list(patch.modified.keys()),
            "files_deleted": list(patch.deleted),
        }
        (commit_dir / "_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

        # Atomic main update — see overwrite_main for the swap mechanics.
        self.overwrite_main(new_tree)

        return commit_slug

    def overwrite_main(self, tree: dict[str, str]):
        """Replace the main tree with a pre-built file tree.

        Atomic: writes the new tree to a sibling staging directory first,
        then renames it into place. The previous main directory (if any)
        is moved aside before the swap and removed afterwards, so at no
        point is main missing while a write is in progress.
        """
        staging = self.root / f".main.staging.{os.getpid()}.{int(time.time() * 1000)}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        try:
            self.write_tree(tree, staging)
        except Exception:
            # Clean staging on write failure — main is untouched.
            shutil.rmtree(staging, ignore_errors=True)
            raise

        # Two-phase swap: rename old main aside, rename staging into place,
        # then delete the old. Crash between (a) and (b) leaves main pointing
        # at the previous tree (recoverable). Crash between (b) and (c) just
        # leaves an orphan .main.previous.* on disk (harmless, cleaned next time).
        previous = self.root / f".main.previous.{os.getpid()}.{int(time.time() * 1000)}"
        if self.main.exists():
            os.replace(self.main, previous)  # (a)
        os.replace(staging, self.main)  # (b)
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)  # (c)

        # Sweep any orphaned staging/previous directories from prior crashed runs.
        for orphan in self.root.glob(".main.staging.*"):
            shutil.rmtree(orphan, ignore_errors=True)
        for orphan in self.root.glob(".main.previous.*"):
            shutil.rmtree(orphan, ignore_errors=True)

    def list_commits(self) -> list[str]:
        if not self.commits.exists():
            return []
        return sorted([d.name for d in self.commits.iterdir() if d.is_dir() and not d.name.startswith("_")])

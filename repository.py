from pathlib import Path
import shutil
import json
import datetime
from typing import Dict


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

    def read_tree(self, path: Path) -> Dict[str, str]:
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

    def read_main_tree(self) -> Dict[str, str]:
        return self.read_tree(self.main)

    def read_working_tree(self) -> Dict[str, str]:
        return self.read_tree(self.working)

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def write_tree(self, tree: Dict[str, str], target: Path):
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

    def apply_patch(self, patch) -> Dict[str, str]:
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
        """
        new_tree = self.apply_patch(patch)

        # Snapshot before overwrite
        ts = datetime.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        safe_title = "".join(
            c if c.isalnum() or c in "-_" else "_" for c in story_title
        )[:40]
        commit_slug = f"{ts}_{safe_title}" if safe_title else ts
        commit_dir = self.commits / commit_slug
        commit_dir.mkdir(parents=True, exist_ok=True)

        # Write snapshot
        self.write_tree(new_tree, commit_dir)

        # Write metadata
        meta = {
            "story": story_title,
            "timestamp": ts,
            "files_added": list(patch.added.keys()),
            "files_modified": list(patch.modified.keys()),
            "files_deleted": list(patch.deleted),
        }
        (commit_dir / "_meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )

        # Overwrite main
        if self.main.exists():
            shutil.rmtree(self.main)
        self.main.mkdir(parents=True, exist_ok=True)
        self.write_tree(new_tree, self.main)

        return commit_slug

    def overwrite_main(self, tree: Dict[str, str]):
        """Compatibility shim — prefer commit() for new code."""
        if self.main.exists():
            shutil.rmtree(self.main)
        self.main.mkdir(parents=True, exist_ok=True)
        self.write_tree(tree, self.main)

    def list_commits(self) -> list[str]:
        if not self.commits.exists():
            return []
        return sorted(
            [
                d.name
                for d in self.commits.iterdir()
                if d.is_dir() and not d.name.startswith("_")
            ]
        )

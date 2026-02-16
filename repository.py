from pathlib import Path
import shutil
from typing import Dict


class Repository:
    """
    Local filesystem-backed repository abstraction.

    Structure:
        repo/
            main/       # committed state
            working/    # temporary workspace
            commits/    # optional snapshots
    """

    def __init__(self, root: str = "repo"):
        self.root = Path(root)
        self.main = self.root / "main"
        self.working = self.root / "working"
        self.commits = self.root / "commits"

    def init_repo(self):
        """Ensure repository folders exist."""
        self.main.mkdir(parents=True, exist_ok=True)
        self.working.mkdir(parents=True, exist_ok=True)
        self.commits.mkdir(parents=True, exist_ok=True)

    def read_tree(self, path: Path) -> Dict[str, str]:
        """Read all files under a directory."""
        tree = {}
        if not path.exists():
            return tree

        for file in path.rglob("*"):
            if file.is_file():
                rel = file.relative_to(path)
                try:
                    tree[str(rel)] = file.read_text(encoding="utf-8")
                except Exception:
                    # skip binary or unreadable files
                    continue
        return tree

    def read_main_tree(self) -> Dict[str, str]:
        return self.read_tree(self.main)

    def read_working_tree(self) -> Dict[str, str]:
        return self.read_tree(self.working)

    def create_working_copy(self):
        """Reset working directory to main state."""
        if self.working.exists():
            shutil.rmtree(self.working)
        shutil.copytree(self.main, self.working, dirs_exist_ok=True)

    def reset_working(self):
        """Clear working directory."""
        if self.working.exists():
            shutil.rmtree(self.working)
        self.working.mkdir(parents=True, exist_ok=True)

    def write_tree(self, tree: Dict[str, str], target: Path):
        """Write a dict of files to a directory."""
        for rel_path, content in tree.items():
            file_path = target / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")

    def overwrite_main(self, tree: Dict[str, str]):
        """Replace main tree completely (temporary compatibility mode)."""
        if self.main.exists():
            shutil.rmtree(self.main)
        self.main.mkdir(parents=True, exist_ok=True)
        self.write_tree(tree, self.main)

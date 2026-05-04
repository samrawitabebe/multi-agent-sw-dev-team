from pathlib import Path

from config import DEFAULT_STANDARDS_FILE, STANDARDS_DIR
from utils.text import slug


def _project_path(project_name: str) -> Path:
    return STANDARDS_DIR / f"{slug(project_name)}.md"


def _default_path() -> Path:
    return STANDARDS_DIR / DEFAULT_STANDARDS_FILE


def resolve_path(project_name: str | None) -> Path:
    """Path the agents read at runtime: project file if present, else default."""
    if project_name:
        p = _project_path(project_name)
        if p.exists():
            return p
    return _default_path()


def read(project_name: str | None) -> tuple[str, str]:
    """Returns (content, scope). scope ∈ {'project', 'default', 'empty'}."""
    if project_name:
        p = _project_path(project_name)
        if p.exists():
            return p.read_text(encoding="utf-8"), "project"
    d = _default_path()
    if d.exists():
        return d.read_text(encoding="utf-8"), "default"
    return "", "empty"


def write(project_name: str | None, content: str) -> Path:
    STANDARDS_DIR.mkdir(parents=True, exist_ok=True)
    target = _project_path(project_name) if project_name else _default_path()
    target.write_text(content, encoding="utf-8")
    return target

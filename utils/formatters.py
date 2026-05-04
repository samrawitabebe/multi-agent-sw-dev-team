from models import CodeIncrement


def format_codebase(tree: dict[str, str]) -> str:
    if not tree:
        return "(empty — no files yet)"
    parts = []
    for path, content in sorted(tree.items()):
        parts.append(f"### {path}\n```\n{content}\n```")
    return "\n\n".join(parts)


def format_acceptance_criteria(criteria: list[str]) -> str:
    return "\n".join(f"- {c}" for c in criteria)


def build_patch_context(artifact: CodeIncrement, manifest_only: bool = False) -> str:
    """Render a CodeIncrement for inclusion in a prompt.

    `manifest_only=True` lists paths only — use this when the actual file
    content lives on the branch (integrated mode) and the patch's string
    values are empty placeholders. Otherwise renders full content blocks.
    """
    if not artifact:
        return "No code available"
    patch = artifact.patch
    parts = []
    if manifest_only:
        for k in patch.added:
            parts.append(f"- ADDED: {k}")
        for k in patch.modified:
            parts.append(f"- MODIFIED: {k}")
        for k in patch.deleted:
            parts.append(f"- DELETED: {k}")
        return "\n".join(parts) if parts else "(no changes)"
    for k, v in patch.added.items():
        parts.append(f"### ADDED: {k}\n```\n{v}\n```")
    for k, v in patch.modified.items():
        parts.append(f"### MODIFIED: {k}\n```\n{v}\n```")
    for k in patch.deleted:
        parts.append(f"### DELETED: {k}")
    return "\n\n".join(parts) if parts else "No changes in patch"

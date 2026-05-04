from datetime import datetime, timezone
from pathlib import Path

from models import DeploymentRecord


def render_report(
    *,
    project_name: str,
    log: list[DeploymentRecord],
    image_tag: str,
    tar_path: Path,
    port: int,
    test_cmd: str,
) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    deployed = [r for r in log if r.status == "SUCCESS"]
    skipped = [r for r in log if r.status == "SKIPPED"]
    failed = [r for r in log if r.status == "FAILED"]
    aborted = [r for r in log if r.status == "ABORTED"]

    out: list[str] = [
        f"# Deployment report — {project_name}",
        "",
        f"Built: {timestamp}",
        "",
        "## Image",
        "",
        f"- File: `{tar_path.name}`",
        f"- Tag: `{image_tag}`",
        f"- Load: `docker load -i {tar_path.name}`",
        f"- Run: `docker run --rm -p {port}:{port} {image_tag}`",
        "- Verify by exercising each acceptance criterion below against the running service.",
        "",
    ]

    if test_cmd:
        out.extend(
            [
                "## Tests inside the image",
                "",
                f'- Run: `docker run --rm {image_tag} sh -c "{test_cmd}"`',
                "",
            ]
        )

    out.extend([f"## Deployed stories ({len(deployed)})", ""])
    if not deployed:
        out.extend(["_No stories were successfully deployed._", ""])
    for r in deployed:
        out.extend(_render_record(r, include_reason=False))

    if skipped:
        out.extend([f"## Skipped stories ({len(skipped)})", ""])
        for r in skipped:
            out.extend(_render_record(r, include_reason=True))

    if failed:
        out.extend([f"## Failed stories ({len(failed)})", ""])
        for r in failed:
            out.extend(_render_record(r, include_reason=True))

    if aborted:
        out.extend([f"## Aborted stories ({len(aborted)})", ""])
        for r in aborted:
            out.extend(_render_record(r, include_reason=True))

    return "\n".join(out).rstrip() + "\n"


def _render_record(record: DeploymentRecord, *, include_reason: bool) -> list[str]:
    lines = [f"### {record.story_title}", ""]
    if record.story_description:
        lines.extend([record.story_description, ""])
    if include_reason:
        lines.extend([f"**Reason:** {record.details}", ""])
    if record.acceptance_criteria:
        lines.append("**Acceptance criteria:**")
        for c in record.acceptance_criteria:
            lines.append(f"- {c}")
        lines.append("")
    return lines

"""Verify the GitHub MCP tool surface the reviewer LLM uses to diagnose
CI failures. Two stages: list the run's jobs, then fetch logs per failed
job. The reviewer agent calls these via its own MCP toolset; these tests
just confirm the calls work and the response shapes are what we expect.

Run with:
    GITHUB_TOKEN=... TEST_REPO_NAME=<repo> TEST_FAILED_RUN_ID=<id> \\
        poetry run pytest -m llm tests/llm/test_actions_logs.py -v -s

`TEST_FAILED_RUN_ID` is the numeric id at the end of an Actions run URL
in your browser. Use a recent run that you know failed.
"""

import os

import pytest

from config import GITHUB_OWNER, GITHUB_TOKEN
from github_repository import _unwrap_mcp
from tools.mcp_tools import github_mcp_tool


def _fixture() -> tuple[str, int]:
    repo_name = os.getenv("TEST_REPO_NAME")
    run_id_str = os.getenv("TEST_FAILED_RUN_ID")
    if not GITHUB_TOKEN or not repo_name or not run_id_str:
        pytest.skip("Set GITHUB_TOKEN, TEST_REPO_NAME, TEST_FAILED_RUN_ID to run this test.")
    if not run_id_str.isdigit():
        pytest.skip(
            f"TEST_FAILED_RUN_ID must be the full numeric run id (got {run_id_str!r}). "
            "Find it at the end of an Actions run URL: .../actions/runs/12345678901."
        )
    return repo_name, int(run_id_str)


def _extract_jobs(data: object) -> list:
    """Walk down nested `jobs` keys until we hit a list. Used in tests only."""
    node = data
    for _ in range(3):
        if isinstance(node, dict) and "jobs" in node:
            node = node["jobs"]
            continue
        break
    return node if isinstance(node, list) else []


@pytest.mark.llm
@pytest.mark.asyncio
async def test_list_workflow_jobs_returns_failed_job() -> None:
    """`actions_list(method='list_workflow_jobs', resource_id=<run_id>)`
    should return the run's jobs and at least one failed entry."""
    repo_name, run_id = _fixture()
    async with github_mcp_tool("reviewer") as tool:
        raw = await tool.call_tool(
            "actions_list",
            method="list_workflow_jobs",
            owner=GITHUB_OWNER,
            repo=repo_name,
            resource_id=str(run_id),
        )
        unwrapped = _unwrap_mcp(raw)
        print(f"\n=== list_workflow_jobs unwrapped ({type(unwrapped).__name__}) ===")
        print(repr(unwrapped)[:2500])
        jobs = _extract_jobs(unwrapped)
        assert jobs, f"No jobs in response: {repr(unwrapped)[:300]}"
        failed = [j for j in jobs if isinstance(j, dict) and j.get("conclusion") not in (None, "success", "skipped")]
        assert failed, (
            f"TEST_FAILED_RUN_ID must point to a run with at least one FAILED job — "
            f"this run has {len(jobs)} job(s) but none failed. Pick a different run id."
        )


@pytest.mark.llm
@pytest.mark.asyncio
async def test_get_job_logs_returns_logs_content() -> None:
    """`get_job_logs(job_id=<id>, return_content=True, tail_lines=N)`
    should return inline log text under the `logs_content` key."""
    repo_name, run_id = _fixture()
    async with github_mcp_tool("reviewer") as tool:
        jobs_raw = await tool.call_tool(
            "actions_list",
            method="list_workflow_jobs",
            owner=GITHUB_OWNER,
            repo=repo_name,
            resource_id=str(run_id),
        )
        jobs = _extract_jobs(_unwrap_mcp(jobs_raw))
        failed = next(
            (j for j in jobs if isinstance(j, dict) and j.get("conclusion") not in (None, "success", "skipped")),
            None,
        )
        assert failed, "No failed job in the run — pick a different TEST_FAILED_RUN_ID."
        job_id = int(failed["id"])

        raw = await tool.call_tool(
            "get_job_logs",
            owner=GITHUB_OWNER,
            repo=repo_name,
            job_id=job_id,
            return_content=True,
            tail_lines=250,
        )
        unwrapped = _unwrap_mcp(raw)
        print(f"\n=== get_job_logs unwrapped ({type(unwrapped).__name__}) ===")
        print(repr(unwrapped)[:2500])
        assert isinstance(unwrapped, dict), f"Expected dict, got {type(unwrapped).__name__}"
        logs = unwrapped.get("logs_content")
        assert isinstance(logs, str) and logs, "Expected non-empty `logs_content` string in response."
        print("\nLog tail (last 4KB):")
        print(logs[-4000:])

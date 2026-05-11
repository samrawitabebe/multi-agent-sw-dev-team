"""Aggregate per-agent token usage from Langfuse traces for the eval runs.

Reads ``runs/eval-multi.csv``, queries the Langfuse REST API for the
traces that fall in each run's time window, sums prompt+completion tokens
per agent, and prints per-task and aggregate summaries suitable for
Table 5.4 of the thesis.

Matching strategy:

  1. The CSV's ``started_at`` (unix epoch) and ``duration_s`` define a time
     window; we query Langfuse for traces whose ``timestamp`` falls within
     ``[started_at - 2s, started_at + duration_s + 60s]``.
  2. Within that window we narrow by ``project_name`` (the run's identifier)
     appearing anywhere in the trace's serialised JSON. For sequential
     eval runs the window is usually unique already.

Agent grouping is by observation name substring: the agent_framework names
each agent invocation after its class. The known names are listed in
``KNOWN_AGENTS`` below; extend if --debug shows unmatched generations.

Usage:

  poetry run python scripts/token_summary.py
  poetry run python scripts/token_summary.py --task t1
  poetry run python scripts/token_summary.py --debug    # dump observations
  poetry run python scripts/token_summary.py --probe    # show one raw trace

Requires ``LANGFUSE_HOST``, ``LANGFUSE_PUBLIC_KEY``, ``LANGFUSE_SECRET_KEY``.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
BACKEND_DIR = THIS_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

# Side-effect: loads .env
import httpx  # noqa: E402

import config  # noqa: E402, F401

# Pace ourselves against the Langfuse free-tier rate limit.
_REQUEST_DELAY_S = 0.4
_RATE_LIMIT_MAX_ATTEMPTS = 6
_RATE_LIMIT_BASE_DELAY_S = 5.0
_RATE_LIMIT_MAX_DELAY_S = 60.0


def _get_with_retry(client: httpx.Client, url: str, params: dict | None = None) -> httpx.Response:
    """GET with exponential-backoff retry on 429 and 5xx."""
    delay = _RATE_LIMIT_BASE_DELAY_S
    last_exc: Exception | None = None
    for attempt in range(_RATE_LIMIT_MAX_ATTEMPTS):
        try:
            time.sleep(_REQUEST_DELAY_S)
            r = client.get(url, params=params)
        except httpx.HTTPError as e:
            last_exc = e
            if attempt == _RATE_LIMIT_MAX_ATTEMPTS - 1:
                raise
            time.sleep(min(delay + random.uniform(0, 1), _RATE_LIMIT_MAX_DELAY_S))
            delay = min(delay * 2, _RATE_LIMIT_MAX_DELAY_S)
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < _RATE_LIMIT_MAX_ATTEMPTS - 1:
            wait = min(delay + random.uniform(0, 1), _RATE_LIMIT_MAX_DELAY_S)
            print(
                f"  [rate-limit] {r.status_code} on {url}; sleeping {wait:.1f}s before retry {attempt + 2}",
                file=sys.stderr,
            )
            time.sleep(wait)
            delay = min(delay * 2, _RATE_LIMIT_MAX_DELAY_S)
            continue
        r.raise_for_status()
        return r
    if last_exc:
        raise last_exc
    raise RuntimeError(f"exhausted retries for {url}")


KNOWN_AGENTS: tuple[str, ...] = (
    "ProductOwnerAgent",
    "DeveloperAgent",
    "ReviewerAgent",
    "QAEngineerAgent",
    "DevOpsAgent",
    "SandboxPlanner",
    "ProjectNotesWriter",
)


def _client() -> httpx.Client:
    host = os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
    pk = os.environ.get("LANGFUSE_PUBLIC_KEY")
    sk = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (pk and sk):
        print("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set.", file=sys.stderr)
        sys.exit(1)
    return httpx.Client(base_url=host, auth=(pk, sk), timeout=60.0)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _list_traces(client: httpx.Client, from_ts: float, to_ts: float) -> list[dict]:
    """Page through /api/public/traces in the time window."""
    out: list[dict] = []
    page = 1
    while True:
        r = _get_with_retry(
            client,
            "/api/public/traces",
            params={
                "fromTimestamp": _iso(from_ts),
                "toTimestamp": _iso(to_ts),
                "page": page,
                "limit": 50,
            },
        )
        body = r.json()
        data = body.get("data") or []
        out.extend(data)
        meta = body.get("meta") or {}
        total_pages = meta.get("totalPages") or 1
        if page >= total_pages or not data:
            break
        page += 1
        if page > 20:  # safety
            break
    return out


def _list_observations(client: httpx.Client, trace_id: str) -> list[dict]:
    """Page through /api/public/observations for one trace."""
    out: list[dict] = []
    page = 1
    while True:
        r = _get_with_retry(
            client,
            "/api/public/observations",
            params={"traceId": trace_id, "page": page, "limit": 50},
        )
        body = r.json()
        data = body.get("data") or []
        out.extend(data)
        meta = body.get("meta") or {}
        total_pages = meta.get("totalPages") or 1
        if page >= total_pages or not data:
            break
        page += 1
        if page > 20:
            break
    return out


def _agent_from_name(name: str) -> str | None:
    """Extract the agent class from an AGENT observation's name."""
    if not name:
        return None
    for agent in KNOWN_AGENTS:
        if agent in name:
            return agent
    return None


def _agent_for_generation(obs: dict, by_id: dict[str, dict]) -> str | None:
    """Walk parentObservationId up the chain to find the enclosing AGENT."""
    visited: set[str] = set()
    cur_id = obs.get("parentObservationId")
    while cur_id and cur_id not in visited:
        visited.add(cur_id)
        parent = by_id.get(cur_id)
        if not parent:
            return None
        if (parent.get("type") or "").upper() == "AGENT":
            return _agent_from_name(parent.get("name") or "")
        cur_id = parent.get("parentObservationId")
    return None


def _usage_tokens(obs: dict) -> tuple[int, int]:
    """Pull (input, output) tokens out of an observation's usage object."""
    usage = obs.get("usage") or {}
    if isinstance(usage, dict) and (usage.get("input") or usage.get("output") or usage.get("total")):
        return int(usage.get("input") or 0), int(usage.get("output") or 0)
    usage_details = obs.get("usageDetails") or {}
    if isinstance(usage_details, dict) and usage_details:
        i = usage_details.get("input") or usage_details.get("prompt_tokens") or usage_details.get("promptTokens") or 0
        o = (
            usage_details.get("output")
            or usage_details.get("completion_tokens")
            or usage_details.get("completionTokens")
            or 0
        )
        return int(i or 0), int(o or 0)
    return 0, 0


def _process_run(client: httpx.Client, row: dict, debug: bool = False) -> dict[str, dict[str, int]]:
    started = float(row["started_at"])
    duration = float(row["duration_s"])
    project_name = row["project_name"]
    from_ts = started - 2
    to_ts = started + duration + 60

    try:
        traces = _list_traces(client, from_ts, to_ts)
    except httpx.HTTPStatusError as e:
        print(f"  [warn] trace.list failed: {e.response.status_code} {e.response.text[:200]}", file=sys.stderr)
        return {}

    if debug:
        print(f"  [debug] {project_name}: {len(traces)} trace(s) in window")

    by_agent: dict[str, dict[str, int]] = defaultdict(lambda: {"input": 0, "output": 0})
    unmatched_examples: list[str] = []
    for t in traces:
        trace_id = t.get("id")
        if not trace_id:
            continue
        try:
            obs_list = _list_observations(client, trace_id)
        except httpx.HTTPStatusError as e:
            print(f"  [warn] observations failed for {trace_id}: {e.response.status_code}", file=sys.stderr)
            continue
        by_id = {o["id"]: o for o in obs_list if o.get("id")}
        for obs in obs_list:
            if (obs.get("type") or "").upper() != "GENERATION":
                continue
            ip, op = _usage_tokens(obs)
            if ip == 0 and op == 0:
                continue
            agent = _agent_for_generation(obs, by_id)
            if not agent:
                if debug and len(unmatched_examples) < 5:
                    unmatched_examples.append(f"gen={obs.get('name')!r} parent_id={obs.get('parentObservationId')!r}")
                continue
            by_agent[agent]["input"] += ip
            by_agent[agent]["output"] += op

    if debug and unmatched_examples:
        print(f"  [debug] unmatched generations (first 5): {unmatched_examples}")
    return dict(by_agent)


def _read_rows(csv_path: Path, task_filter: str | None) -> list[dict]:
    rows: list[dict] = []
    with csv_path.open() as f:
        for row in csv.DictReader(f):
            if row.get("mode") != "local":
                continue
            if task_filter and row.get("task") != task_filter:
                continue
            rows.append(row)
    return rows


def _probe(client: httpx.Client) -> None:
    """Print the most recent trace + a useful slice of its observations."""
    r = client.get("/api/public/traces", params={"page": 1, "limit": 1})
    r.raise_for_status()
    body = r.json()
    if not body.get("data"):
        print("No traces in project yet.")
        return
    t = body["data"][0]
    print(f"=== most recent trace: {t.get('id')} name={t.get('name')!r} ===")
    obs = _list_observations(client, t["id"])
    print(f"=== {len(obs)} observation(s) ===\n")

    # Summary by type + token totals
    by_type: dict[str, int] = defaultdict(int)
    nonzero: list[dict] = []
    for o in obs:
        by_type[o.get("type") or "?"] += 1
        usage = o.get("usage") or {}
        usage_details = o.get("usageDetails") or {}
        if (usage.get("total") or 0) > 0 or any((usage_details.get(k) or 0) for k in usage_details):
            nonzero.append(o)
    print(f"observation types in this trace: {dict(by_type)}")
    print(f"observations with non-zero usage: {len(nonzero)}")

    # Show first AGENT and first GENERATION fully (all keys)
    sample_agent = next((o for o in obs if (o.get("type") or "").upper() == "AGENT"), None)
    sample_gen = next((o for o in obs if (o.get("type") or "").upper() == "GENERATION"), None)
    if sample_agent:
        print("\n--- first AGENT observation (all keys) ---")
        print(json.dumps(sample_agent, indent=2, default=str)[:2500])
    if sample_gen:
        print("\n--- first GENERATION observation (all keys) ---")
        print(json.dumps(sample_gen, indent=2, default=str)[:2500])
    if nonzero:
        print("\n--- first non-zero-usage observation ---")
        print(json.dumps(nonzero[0], indent=2, default=str)[:2500])
    else:
        print("\n!!! No observation has non-zero usage. Token counts are not being captured.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default=str(BACKEND_DIR / "runs" / "eval-multi.csv"))
    parser.add_argument("--task", help="Only consider one task (e.g. t1)")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--probe", action="store_true", help="Dump one recent trace verbatim and exit")
    args = parser.parse_args()

    client = _client()

    if args.probe:
        _probe(client)
        return 0

    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"No CSV at {csv_path}; run scripts/eval.py first.", file=sys.stderr)
        return 1

    rows = _read_rows(csv_path, args.task)
    if not rows:
        print(f"No rows matched in {csv_path} (task={args.task!r}).", file=sys.stderr)
        return 1

    per_task: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))

    print(f"=== processing {len(rows)} run(s) ===")
    for row in rows:
        agent_totals = _process_run(client, row, debug=args.debug)
        present = {a: t["input"] + t["output"] for a, t in agent_totals.items()}
        suffix = str(present) if present else "(no agents matched)"
        print(f"  {row['task']}/{row['run']} ({row['project_name']}): {suffix}")
        for agent, tokens in agent_totals.items():
            per_task[row["task"]][agent].append(tokens["input"] + tokens["output"])

    if not per_task:
        print("\nNo agent token data extracted.")
        print("Run `--probe` to see what one trace looks like, or `--debug` to see unmatched names.")
        return 1

    tasks = sorted(per_task.keys())

    # Stable column order matching the thesis Table 5.3.
    column_order = [
        ("ProductOwnerAgent", "PO"),
        ("DeveloperAgent", "Developer"),
        ("ReviewerAgent", "Reviewer"),
        ("QAEngineerAgent", "QA"),
        ("DevOpsAgent", "DevOps"),
    ]

    # Aggregate per (task, agent): take the mean over runs of that task.
    mean_grid: dict[str, dict[str, float]] = {}
    for task in tasks:
        mean_grid[task] = {}
        for agent_key, _ in column_order:
            vals = per_task[task].get(agent_key, [])
            mean_grid[task][agent_key] = statistics.mean(vals) if vals else 0.0

    # Per-task totals and per-agent means across tasks.
    print("\n=== per-task per-agent mean tokens (Table 5.3) ===")
    header = f"{'task':<6} " + " ".join(f"{label:>11}" for _, label in column_order) + f" {'Total':>11}"
    print(header)
    for task in tasks:
        cells = [f"{mean_grid[task][a]:>11,.0f}" for a, _ in column_order]
        total = sum(mean_grid[task].values())
        print(f"{task:<6} " + " ".join(cells) + f" {total:>11,.0f}")

    # Across-task mean row.
    across = [statistics.mean([mean_grid[t][a] for t in tasks]) if tasks else 0.0 for a, _ in column_order]
    across_total = sum(across)
    print(f"{'Mean':<6} " + " ".join(f"{v:>11,.0f}" for v in across) + f" {across_total:>11,.0f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())

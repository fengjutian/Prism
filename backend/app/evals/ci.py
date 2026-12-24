"""Submit a shared evaluation batch and fail closed on missing or incomplete reports."""

import argparse
import os
import sys
import time

import httpx


def check(client: httpx.Client, suite: str, agent: str, threshold: int, timeout: int) -> int:
    deadline = time.monotonic() + timeout
    cases = client.get(f"suites/{suite}", timeout=min(timeout, 30)).raise_for_status().json()["cases"]
    names = [case["name"] for case in cases]
    if not names or len(set(names)) != len(names) or time.monotonic() >= deadline:
        return 2
    payload = {"suite_id": suite, "agent_id": agent, "threshold": threshold}
    response = client.post("jobs", json=payload, timeout=min(deadline - time.monotonic(), 30)).raise_for_status()
    job_id = response.json()["id"]
    print(f"Evaluation job {job_id}", flush=True)
    while (remaining := deadline - time.monotonic()) > 0:
        report = client.get(f"jobs/{job_id}", timeout=min(remaining, 30)).raise_for_status().json()
        if (report.get("id"), report.get("suite_id"), report.get("agent_id"), report.get("threshold")) != (
            job_id,
            suite,
            agent,
            threshold,
        ):
            return 2
        status = report.get("status")
        if status not in ("queued", "running"):
            print(f"Evaluation status: {status}")
            if status != "passed" or report.get("gate") is not True:
                return 1
            results = report.get("results")
            if not isinstance(results, list) or [r.get("name") for r in results] != names:
                return 2
            passed = 0
            for result in results:
                failures = result.get("failures")
                if not isinstance(failures, list) or "execution" in failures or not result.get("runId"):
                    return 2
                passed += not failures
            return 0 if passed * 100 >= threshold * len(names) and time.monotonic() < deadline else 2
        time.sleep(min(3, max(0, deadline - time.monotonic())))
    print("Evaluation timed out. The remote job may still be active.", file=sys.stderr)
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Prism server origin")
    parser.add_argument("--suite", required=True)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--threshold", type=int, default=100)
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    key = os.environ.get("PRISM_API_KEY")
    if not key or not 1 <= args.threshold <= 100 or args.timeout < 1:
        parser.error("Set PRISM_API_KEY, threshold 1-100 and a positive timeout.")
    url = httpx.URL(args.url)
    if url.scheme != "https" and not (url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"}):
        parser.error("Use HTTPS or a loopback server.")
    try:
        with httpx.Client(
            base_url=url.join("/api/v1/evaluations/"),
            headers={"Authorization": f"Bearer {key}"},
        ) as client:
            return check(client, args.suite, args.agent, args.threshold, args.timeout)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"Evaluation unavailable: {type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

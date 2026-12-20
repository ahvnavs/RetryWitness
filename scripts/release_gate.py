"""Enforceable release gate checking CI status for the candidate commit."""

import json
import subprocess
import sys


def main() -> int:
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    out = subprocess.check_output(
        ["gh", "run", "list", "--workflow=ci.yml", "--commit", sha, "--json", "databaseId,conclusion,status"],
        text=True,
    )
    runs = json.loads(out)
    passed = [r for r in runs if r.get("status") == "completed" and r.get("conclusion") == "success"]
    if len(passed) < 1:
        print(f"RELEASE GATE BLOCKED: no completed successful CI run for {sha}", file=sys.stderr)
        return 1
    print(f"RELEASE GATE PASSED: {len(passed)} successful CI run(s) for {sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

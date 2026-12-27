#!/usr/bin/env python3
"""CI on your own fork, where jobs start at once instead of queueing behind everybody's pull requests (docs/areas/merging.md).

  fork_ci.py cache          bring the fork's main up to date and let CI run on it: that saves the build cache branches start from
  fork_ci.py run BRANCH     CI on BRANCH, which is on the fork already; waits, and ends at the first failure or when all is green
  fork_ci.py wait BRANCH    only the waiting, for a run that is on
  fork_ci.py pr NUMBER      the fork passed this pull request's very commit: cancel the same CI in the main repository

macOS is never waited for. One run at a time: a second is refused while one is on. It needs `gh`, signed in, and Actions turned on in the
fork (its Actions tab).
"""
import json, os, subprocess, sys, time

from check import files

REPO = os.environ.get("BIMCRAFT_REPO", "IPedrax/BIMCraft")
BAD = ("failure", "cancelled", "timed_out", "startup_failure", "action_required")


def run(*args, ok=False):
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode and not ok:
        sys.exit(f"{' '.join(args[:5])}: {r.stderr.strip()[:400]}")
    return r


def api(path):
    for wait in (5, 20, 60, 180, 0):  # GitHub or the line may be away for a moment
        r = run("gh", "api", path, ok=True)
        if not r.returncode:
            return json.loads(r.stdout)
        if "HTTP 4" in r.stderr and "rate limit" not in r.stderr:
            break  # asking again won't help
        time.sleep(wait)
    sys.exit(f"gh api {path}: {r.stderr.strip()[:300]}")


def fork():
    name = os.environ.get("BIMCRAFT_FORK") or f"{api('user')['login']}/{REPO.split('/')[1]}"
    if name == REPO:
        sys.exit("your account owns the main repository: set BIMCRAFT_FORK to a fork in another account")
    return name


def ci_runs(repo, query):
    return [r for r in api(f"repos/{repo}/actions/runs?per_page=50&{query}")["workflow_runs"] if r["name"] == "CI"]


def state(repo, number):
    """How a run stands without macOS: green, failed or running, and its jobs."""
    jobs = [j for j in api(f"repos/{repo}/actions/runs/{number}/jobs?per_page=100")["jobs"] if not j["name"].startswith("macOS")]
    if any(j["conclusion"] in BAD for j in jobs):
        return "failed", jobs
    planned = any(j["name"].startswith("Windows") for j in jobs)  # the matrix is there only once Plan has run
    return ("green" if planned and all(j["conclusion"] in ("success", "skipped") for j in jobs) else "running"), jobs


def alone(repo):
    for status in ("in_progress", "queued"):
        for r in ci_runs(repo, f"status={status}"):
            if state(repo, r["id"])[0] == "running":
                sys.exit(f"CI is on already for {r['head_branch']}: {r['html_url']}\nWait for it, or cancel it: gh run cancel {r['id']} -R {repo}")


def started(repo, branch, sha, after=0):
    for _ in range(24):
        for r in ci_runs(repo, f"branch={branch}"):
            if r["head_sha"] == sha and r["id"] > after:
                return r
        time.sleep(5)
    sys.exit("GitHub hasn't started a run: is Actions turned on in the fork (its Actions tab)?")


def wait(repo, r):
    print(r["html_url"], flush=True)
    while True:
        how, jobs = state(repo, r["id"])
        if how != "running":
            break
        time.sleep(60)
    for j in sorted(jobs, key=lambda j: j["name"]):
        print(f"{j['conclusion'] or j['status']:12} {j['name']}")
    if how == "green":
        print("GREEN, macOS not waited for")
        return
    for j in jobs:
        if j["conclusion"] in BAD:
            print(f"\nwhy: gh api --allow-escape-sequences repos/{repo}/actions/jobs/{j['id']}/logs | grep -nE 'FAILED|panicked|error'")
    sys.exit("FAILED. The other jobs run on: read them all before the next push")


def head(repo, branch):
    found = run("git", "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}").stdout.split()
    if not found:
        sys.exit(f"{branch} is not on {repo}: push it first")
    return found[0]


def main():
    if len(sys.argv) != (2 if sys.argv[1:] == ["cache"] else 3) or sys.argv[1] not in ("cache", "run", "wait", "pr"):
        sys.exit(__doc__)
    what = sys.argv[1]
    mine = fork()
    if what == "pr":
        sha = json.loads(run("gh", "pr", "view", sys.argv[2], "-R", REPO, "--json", "headRefOid").stdout)["headRefOid"]
        if not any(state(mine, r["id"])[0] == "green" for r in ci_runs(mine, f"head_sha={sha}")):
            sys.exit(f"the fork has no green run of {sha[:9]}: leave the main repository's alone")
        for r in ci_runs(REPO, f"head_sha={sha}&event=pull_request"):
            if r["status"] != "completed":
                run("gh", "run", "cancel", str(r["id"]), "-R", REPO)
                print(f"cancelled {r['html_url']}: the fork passed the same commit")
        return
    if what == "wait":
        sha = head(mine, sys.argv[2])
        return wait(mine, started(mine, sys.argv[2], sha))
    alone(mine)
    if what == "cache":
        run("gh", "repo", "sync", mine, "--branch", "main")
        branch, sha = "main", head(mine, "main")
        if any(state(mine, r["id"])[0] == "green" for r in ci_runs(mine, f"head_sha={sha}&branch=main")):
            print("the fork's main has passed already, its cache is there")
            return
        time.sleep(20)
        if any(r["head_sha"] == sha and r["status"] != "completed" for r in ci_runs(mine, "branch=main")):  # the push started it
            return wait(mine, started(mine, "main", sha))
    else:
        branch = sys.argv[2]
        here, sha = run("git", "rev-parse", branch).stdout.strip(), head(mine, branch)
        if here != sha:
            sys.exit(f"{branch} is {here[:9]} here and {sha[:9]} on the fork: push it first")
        checked = os.path.join(run("git", "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip(), "merge-prs", "checked")
        if not os.path.exists(checked) or files(branch) not in open(checked).read().split():
            sys.exit("these files haven't passed `ci/merge/check.py full` here: run that first, it finds in minutes what CI finds in hours")
    last = max([r["id"] for r in ci_runs(mine, f"branch={branch}")], default=0)
    run("gh", "workflow", "run", "ci.yml", "-R", mine, "--ref", branch)
    wait(mine, started(mine, branch, sha, last))


if __name__ == "__main__":
    main()

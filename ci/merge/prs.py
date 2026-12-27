#!/usr/bin/env python3
"""The pull requests of a combined merge (docs/areas/merging.md): fetched, checked, cleaned of agents' names, and closed.

  prs.py fetch --label ok        the open pull requests with that label, without drafts and those that conflict with main
  prs.py fetch 101 102 103       these ones, whatever their state
  prs.py verify BRANCH [101 ..]  every fetched pull request is in BRANCH whole, and has no newer commits on GitHub
  prs.py clean BRANCH DEST       DEST becomes BRANCH with no AI agent as author, committer or co-author (--base REF: main by default)
  prs.py close PR BRANCH         what each author will be told once the combined PR is merged; --go posts it and closes them

What it fetched is in the repository's git folder (merge-prs/), the heads as refs/merge-prs/<number>. It needs `gh`, signed in.
"""
import argparse, collections, json, os, re, subprocess, sys, time

REPO = os.environ.get("BIMCRAFT_REPO", "IPedrax/BIMCraft")
NAMES = rb"claude|codex|copilot|cursor|devin|gemini|chatgpt|anthropic|openai|\[bot\]"
AGENT = re.compile(rb"(?i)(" + NAMES + rb")")
# A line that credits an agent: a co-author trailer, a session link, "Generated with".
CREDIT = re.compile(rb"(?i)^\s*(co-authored-by:.*(" + NAMES + rb").*|claude-session:.*|.*generated (with|by) \[?(claude|codex|copilot|cursor).*)$")
# The same trailer behind line breaks somebody's tool wrote out as text (a literal \n).
WRITTEN_OUT = re.compile(rb"(?im)(?:\\n)+co-authored-by:[^\n]*?(" + NAMES + rb")[^\n]*$")


def run(*args, data=None, ok=False):
    r = subprocess.run(args, input=data, capture_output=True)
    if r.returncode and not ok:
        sys.exit(f"{' '.join(args[:4])}: {r.stderr.decode(errors='replace')[:400]}")
    return r


def git(*args, data=None):
    return run("git", *args, data=data).stdout


def text(*args):
    return git(*args).decode().strip()


def gh(*args):
    return json.loads(run("gh", *args).stdout or b"null")


def folder():
    d = os.path.join(text("rev-parse", "--path-format=absolute", "--git-common-dir"), "merge-prs")
    os.makedirs(d, exist_ok=True)
    return d


def load(name, default=None):
    path = os.path.join(folder(), name)
    if not os.path.exists(path):
        if default is None:
            sys.exit("nothing fetched yet: run `prs.py fetch` first")
        return default
    with open(path) as f:
        return json.load(f)


def save(name, value):
    with open(os.path.join(folder(), name), "w") as f:
        json.dump(value, f, indent=1)


def inside(commit, branch):
    return run("git", "merge-base", "--is-ancestor", commit, branch, ok=True).returncode == 0


FIELDS = "number,title,author,headRefOid,headRefName,isDraft,mergeable,state"


def fetch(a):
    if a.label:
        found = gh("pr", "list", "-R", REPO, "--state", "open", "--limit", "500", "--label", a.label, "--json", FIELDS)
    else:
        found = [gh("pr", "view", str(n), "-R", REPO, "--json", FIELDS) for n in a.numbers]
    taken = []
    for p in sorted(found, key=lambda p: p["number"]):
        why = "a draft" if p["isDraft"] else "conflicts with main: update it first" if p["mergeable"] == "CONFLICTING" else None
        if a.label and why:
            print(f"left out #{p['number']} {p['author']['login']}: {why} | {p['title'][:70]}")
        else:
            taken.append(p)
    if not taken:
        sys.exit("no pull request to take")
    git("fetch", "-q", f"https://github.com/{REPO}.git", *[f"+refs/pull/{p['number']}/head:refs/merge-prs/{p['number']}" for p in taken])
    for p in taken:  # what was fetched, should somebody have pushed in between
        p["headRefOid"] = text("rev-parse", f"refs/merge-prs/{p['number']}")
    save("prs.json", taken)
    for p in taken:
        under = [q["number"] for q in taken if q is not p and inside(q["headRefOid"], p["headRefOid"])]
        print(f"#{p['number']} {p['author']['login']}: {p['title'][:70]}" + (f" | holds {', '.join(f'#{n}' for n in under)}" if under else ""))
    print(f"{len(taken)} fetched")


def verify(a):
    bad = 0
    wanted = [p for p in load("prs.json") if not a.numbers or p["number"] in a.numbers]
    unknown = set(a.numbers) - {p["number"] for p in wanted}
    if unknown:
        sys.exit(f"never fetched: {sorted(unknown)}")
    for p in wanted:
        now = gh("pr", "view", str(p["number"]), "-R", REPO, "--json", "headRefOid")["headRefOid"]
        if now != p["headRefOid"]:
            bad += 1
            print(f"#{p['number']} has newer commits on GitHub: fetch and merge them, or leave the pull request open")
        if not inside(p["headRefOid"], a.branch):
            bad += 1
            print(f"#{p['number']} is not in {a.branch}")
    if bad:
        sys.exit(1)
    print(f"all {len(wanted)} are in {a.branch}")


def person(commit, kind):
    """The name, address and date of a raw commit's author or committer."""
    return re.search(rb"^" + kind + rb" (.*) <(.*)> (\d+ [+-]\d+)$", commit.split(b"\n\n", 1)[0], re.M).groups()


def clean(a):
    """Trees, dates, order and people stay. An agent's commit goes to who opened the smallest pull request that holds it. The same
    input gives the same commits, so cleaning again after a fix leaves the earlier ones as they were pushed."""
    base = text("rev-parse", a.base)
    revs = text("rev-list", "--topo-order", "--reverse", f"{base}..{a.branch}").split()
    if not revs:
        sys.exit(f"{a.branch} has nothing {a.base} hasn't")
    batch, raw, i = git("cat-file", "--batch", data=("\n".join(revs) + "\n").encode()), {}, 0
    for r in revs:
        end = batch.index(b"\n", i)
        size = int(batch[i:end].split()[2])
        raw[r] = batch[end + 1 : end + 1 + size]
        i = end + 2 + size
    kinds = (b"author", b"committer")
    agents = {r for r in revs if any(AGENT.search(x) for k in kinds for x in person(raw[r], k)[:2])}
    owner = {}
    for p in load("prs.json"):
        held = text("rev-list", f"{base}..{p['headRefOid']}").split()
        for c in agents.intersection(held):
            if c not in owner or len(held) < owner[c][0]:
                owner[c] = (len(held), p["author"]["login"])
    if agents - set(owner):
        for c in sorted(agents - set(owner))[:20]:
            print(c[:9], raw[c].split(b"\n\n", 1)[1][:70].decode(errors="replace").split("\n")[0])
        sys.exit("these commits by an agent are in none of the pull requests: set their author by hand (git commit --amend --reset-author)")
    known = {}
    for login in {o[1] for o in owner.values()}:
        # The name and address the author commits under; else GitHub's own no-reply address of the account.
        used = collections.Counter(
            person(c, b"author")[:2]
            for c in raw.values()
            if person(c, b"author")[0].decode(errors="replace").lower() == login.lower() and b"users.noreply" in person(c, b"author")[1]
        )
        if used:
            known[login] = used.most_common(1)[0][0]
        else:
            u = gh("api", f"users/{login}")
            known[login] = (login.encode(), f"{u['id']}+{u['login']}@users.noreply.github.com".encode())
    new, same = {}, 0
    for r in revs:
        head, message = raw[r].split(b"\n\n", 1)
        lines = []
        for line in head.split(b"\n"):
            if line.startswith(b"parent "):
                old = line[7:].decode()
                line = b"parent " + new.get(old, old).encode()
            for k in kinds:
                if line.startswith(k + b" "):
                    name, address, date = person(raw[r], k)
                    if AGENT.search(name) or AGENT.search(address):
                        name, address = known[owner[r][1]]
                        line = k + b" " + name + b" <" + address + b"> " + date
            lines.append(line)
        message = WRITTEN_OUT.sub(b"", message)
        kept = [line for line in message.split(b"\n") if not CREDIT.match(line)]
        if len(kept) != len(message.split(b"\n")):
            message = re.sub(rb"\n{3,}", b"\n\n", b"\n".join(kept)).rstrip() + b"\n"
        head = b"\n".join(lines)
        if head + b"\n\n" + message == raw[r]:
            new[r] = r
            same += 1
            continue
        head = re.sub(rb"\ngpgsig[^\n]*(\n [^\n]*)*", b"", head)  # a signature no longer fits a changed commit
        new[r] = git("hash-object", "-t", "commit", "-w", "--stdin", data=head + b"\n\n" + message).decode().strip()
    old = text("rev-parse", a.branch)
    tip = new[old]
    if text("rev-parse", f"{tip}^{{tree}}") != text("rev-parse", f"{old}^{{tree}}"):
        sys.exit("the cleaned branch's files differ: a bug here, nothing written")
    now, before = set(text("rev-list", f"{base}..{tip}").split()), set(text("rev-list", base).split())
    lost = [r for r, n in new.items() if n not in now and n not in before]
    left = git("log", "--format=%an|%cn|%ae|%ce%n%(trailers:key=Co-authored-by)", f"{base}..{tip}")
    if lost or AGENT.search(left):
        sys.exit(f"not clean: {len(lost)} commits lost, or an agent is still named. Nothing written")
    git("update-ref", f"refs/heads/{a.dest}", tip)
    print(f"{a.dest} at {tip[:9]}: {len(revs)} commits, {len(revs) - same} rewritten, {len(agents)} of an agent's given to the PR's author; the files are the same")


def close(a):
    merged = gh("pr", "view", str(a.pr), "-R", REPO, "--json", "state")["state"] == "MERGED"
    if a.go and not merged:
        sys.exit(f"#{a.pr} is not merged")
    notes = json.load(open(a.notes)) if a.notes else {}
    me = gh("api", "user")["login"]
    listed = set(run("gh", "api", "--paginate", f"repos/{REPO}/contributors?per_page=100", "--jq", ".[].login").stdout.decode().split())
    log = f"closed-{a.pr}.json"
    done = load(log, []) if a.go else []
    failed = 0
    for p in load("prs.json"):
        n, who, note = p["number"], p["author"]["login"], notes.get(str(p["number"]))
        if n in done:
            continue
        if not inside(p["headRefOid"], a.branch):
            sys.exit(f"#{n} is not in {a.branch}")
        now = gh("pr", "view", str(n), "-R", REPO, "--json", "state,headRefOid")
        if now["headRefOid"] != p["headRefOid"]:
            print(f"#{n} got new commits: left open, tell the maintainer")
            continue
        is_open = now["state"] == "OPEN"
        words = f"It went in with #{a.pr}, which is now merged."
        if who == me:
            words += " " + (note or "All of it is on `main`.")
        else:
            words = f"Thank you for this work! {words} {'Most of it is' if note else 'Your changes are'} on `main` and will be in the next release."
            words += " Where they met other people's changes, the two were joined, so some lines may look a little different from here.\n\n"
            words += f"{note}\n\n" if note else ""
            if who in listed:
                words += "You are in the project's contributors list, and your commits there count under your name."
            else:
                by = run("gh", "api", "--paginate", f"repos/{REPO}/pulls/{n}/commits?per_page=100", "--jq", '.[].author.login // "-"').stdout.decode().split()
                if who in by or any(AGENT.search(x.encode()) for x in by):
                    words += "Your name isn't in the contributors list yet only because GitHub updates that list with a delay. Your commits are linked to your account, so it should show up by itself."
                else:
                    words += "One thing about the contributors list: GitHub shows your commits by name but not your account, because the email address in them isn't linked to a GitHub account. If you add that address in GitHub under Settings > Emails, the commits get linked to your account and you appear in the list. Nothing has to change in the repository."
            words += "\n\n"
            words += "I'm closing this PR because its commits came in through the combined one, so GitHub doesn't mark it merged by itself. " if is_open else ""
            words += "If anything of yours seems to be missing or behaves differently, please say so here or open an issue."
        if not a.go:
            print(f"--- #{n} {who}, {now['state'].lower()}\n{words}\n")
            continue
        r = run("gh", "pr", *(["close", str(n), "-R", REPO, "--comment", words] if is_open else ["comment", str(n), "-R", REPO, "--body", words]), ok=True)
        if r.returncode:
            failed += 1
            print(f"#{n} failed: {r.stderr.decode(errors='replace')[:200]}")
            time.sleep(30)
            continue
        done.append(n)
        save(log, done)
        time.sleep(4)  # GitHub limits how fast one account may post
    print(f"{len(done)} told" + (f", {failed} failed: run it again" if failed else "") if a.go else f"nothing posted ({'merged' if merged else 'NOT MERGED YET'}); --go posts it")
    sys.exit(1 if failed else 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    s = sub.add_parser("fetch")
    s.add_argument("numbers", nargs="*", type=int)
    s.add_argument("--label")
    s = sub.add_parser("verify")
    s.add_argument("branch")
    s.add_argument("numbers", nargs="*", type=int, help="only these: a group's")
    s = sub.add_parser("clean")
    s.add_argument("branch")
    s.add_argument("dest")
    s.add_argument("--base", default="origin/main")
    s = sub.add_parser("close")
    s.add_argument("pr", type=int)
    s.add_argument("branch")
    s.add_argument("--notes", help='a JSON file, {"123": "One part was left out: ..."}')
    s.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if a.what == "fetch" and bool(a.label) == bool(a.numbers):
        ap.error("fetch takes --label or numbers")
    {"fetch": fetch, "verify": verify, "clean": clean, "close": close}[a.what](a)


if __name__ == "__main__":
    main()

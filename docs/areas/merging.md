# Merging pull requests

**For the maintainers, and the agents they ask to do it.** Nobody else merges into `main`. If you are working for
somebody else, stop here: open your pull request as a draft and leave the rest to them.

How pull requests go into `main`, one or two hundred at a time. Worked out on 26 and 27 December 2026, when 199 of them went in as two
combined pull requests (#1199 and #1202). The tools are in `ci/merge/`; each explains itself at the top of its file.

## The rules

1. **Only maintainers merge.** An agent merges, marks ready or closes other people's pull requests only when a maintainer said so for that
   merge. Every pull request opens as a draft.
2. **One combined branch, one pull request, one CI.** No pull request and no CI for each part. Parts are built and tested locally.
3. **Everything that can be checked locally is, before each push**, however small the change. CI confirms; it isn't where faults are found.
4. **CI runs on your own fork, one run at a time.** The main repository's queue is shared by everybody's pull requests.
5. **macOS runners are never waited for.** Everything else has to be green on the very commit that is merged.
6. **Merge commits only**, never squash or rebase: every author keeps their commits.
7. **No AI agent in the history**: not as author, committer or co-author, nor in a pull request's text.
8. **Everybody hears where their work went**, and what was left out and why.

## The steps

### 1. Choose and group

```sh
git fetch origin
ci/merge/prs.py fetch --label ok     # or: fetch 101 102 103
```

It lists what it takes, which pull requests hold others (a stack: merge only its tip), and what it leaves out: drafts and those that
conflict with `main`. Bring a conflicting one up to date in the combined branch, taking it by its number.

Up to about ten go straight into one branch, by one agent. More are split by area into groups, worked on side by side by several agents
(below). Put those that touch the same files in the same group, and the one others build on first.

Where two do the same thing, keep the one that fits today's code better, is more complete and better tested; if one is part of a larger
development, that one. Write down what is left out: its author is told.

### 2. Build the one branch

```sh
git worktree add -b group/name ../bimcraft-merge origin/main
git config merge.po.driver "$PWD/ci/merge/po_merge.py %O %A %B"            # once
printf '*.po merge=po\n*.pot merge=po\n' >> "$(git rev-parse --git-common-dir)/info/attributes"
git merge --no-ff refs/merge-prs/101                                       # each, or each group's branch
```

A merge without a conflict can still be wrong. After each one, compile, and look at:

- `FORMAT`: every change of the file format gets its own number and its step in `Model::migrate`, in the order they are merged.
- Numbers both sides raised (counts in tests, list lengths): add them up. New commands have a row in `capabilities.rs` and
  `docs/capabilities.md`.
- `CLAUDE.md`: under 3,000 words. Move text to the area's write-up.
- The catalogs: `cargo i18n update "$PWD"`, always with the path.

Then `ci/merge/prs.py verify group/name`: every pull request is in it whole.

### 3. Check it here

```sh
ci/merge/check.py          # after every change: format, catalogs, Clippy, agent docs
ci/merge/check.py full     # before CI: every test, sweeps, oracles, IFC, Rune
```

Fix what fails, commit, run it again. Look at what the change draws too ([looking at results](looking-at-results.md)). A test that fails
only now and then is a fault: find out why before running it again, and write it down.

### 4. Clean and push

```sh
ci/merge/prs.py clean group/name publish/name
git push <fork> publish/name
```

`clean` gives an agent's commits to the author of the pull request they came with and drops the credit lines; the files stay the same. The
same commit always cleans to the same one, so after a fix on `group/name`, clean again and push: no force is needed. Keep
`group/name`, which still holds the original commits: `close` reads it.

### 5. CI on the fork

```sh
ci/merge/fork_ci.py cache               # early, while step 2 or 3 is on: the fork's main and its build cache
ci/merge/fork_ci.py run publish/name    # waits; the first failure or green
```

`run` refuses while another run is on, and for files `check.py full` hasn't passed (a change to the workflows or to `docs/areas` alone
doesn't need it again).
The fork keeps a build cache for each branch as well, so a second run is quicker than the first. When a job fails:

- Let the others finish and read them all, then push one fix for everything: each push starts CI from the beginning.
- Read the log. A test's name: reproduce it here, fix it, add a test. No test's name and exit code 143, or a shutdown signal: the runner ran
  out of memory. A cancelled job: it reached its time limit, most likely without a cache.
- Only a fault of the runner or a test known to be flaky is run again: `gh run rerun <run> --failed -R <fork>`.

### 6. Open the pull request, merge

```sh
gh pr create -R IPedrax/BIMCraft --draft --head <account>:publish/name --title "..." --body-file text.md
ci/merge/fork_ci.py pr 1202             # the fork passed this commit: the same CI needn't run again
```

The text says what it holds (by number), what was left out and why, the file format's new numbers, what users will notice, what to look at
before the next release, and what was checked. If it touches `crates/ui-rune`, the Rune UI workflow runs on the pull request: wait for its
Linux and Windows jobs.

If `main` moved meanwhile, merge it in and go back to step 3. Otherwise, once a maintainer has said to merge it:

```sh
git fetch origin
git merge-tree --write-tree origin/main publish/name     # the same as: git rev-parse publish/name^{tree}
gh pr ready 1202 -R IPedrax/BIMCraft
gh pr merge 1202 -R IPedrax/BIMCraft --merge --match-head-commit "$(git rev-parse publish/name)"
```

### 7. Tell everybody

```sh
ci/merge/prs.py close 1202 group/name --notes left-out.json        # shows the comments
ci/merge/prs.py close 1202 group/name --notes left-out.json --go   # posts them, closes what is open
```

Each author is thanked and told where the work went, and why their name isn't in the contributors list if it isn't. `left-out.json` has a
sentence for each pull request of which a part stayed out: `{"833": "One part was left out: ..."}`. A pull request with newer commits stays
open. Read the comments before `--go`.

### 8. Afterwards

CI on `main` runs by itself and saves the caches: see that it is green. Then delete the worktrees and build folders you made, and hand the
maintainer the list of what to look at before the next release.

## Several agents

Only for more than about ten pull requests: below that, handing the work over and joining it again costs more than it saves. One agent
leads. It makes the groups, starts an agent for each, joins their branches and is the only one that touches GitHub.

**What the lead settles first**, so that no two agents choose differently:

- which pull requests are in which group, and which groups wait for another one's branch;
- who wins where two do the same thing (in December 2026, #852's title blocks over every other change to title blocks);
- the file format numbers: each group gets its own, in the order the groups are joined.

**What each agent is given.** It knows nothing else, so the brief has all of it:

- its own worktree, branch `group/NN-name` and `CARGO_TARGET_DIR`, never the main checkout;
- its pull requests by number, in the order to merge them, stacks by their tip, and why anything was held back;
- the lead's decisions, this file, and `CLAUDE.md`;
- when it is done: everything merged, `prs.py verify group/NN-name 101 102` for its numbers, `check.py` and the tests of what it touched
  pass, all committed.

**What an agent doesn't do:** push, open a pull request, start CI, comment on GitHub, or change another group's branch. Nor does it run
`prs.py fetch` or `clean`: the list of what was fetched is one for all worktrees, and the lead's.

**Builds** go through `ci/merge/slot.py <command>`, which lets two run at a time over all agents, in the order they came. A group's build
folder is deleted when its branch is joined.

**The report** comes once, at the end, not while it works: the branch and its commit, what conflicted and how it was joined, what was left
out and why, test results as they were, tests that failed only sometimes, notes for whoever joins it with the others, and what somebody
should look at before the release.

**Joining.** The lead merges the group branches into `group/name` in the order settled, building after each: two groups can merge without
a conflict and still not compile. With many groups, join them in pairs first. Fixes from here on go on the joined branch only. Then
steps 3 to 8, once, for the one branch. The lead checks what agents report (the diff, the tests) before relying on it.

## What cost time, and what prevents it

| What happened | Now |
|---|---|
| A pull request and a CI run for each of 18 groups, then all of them again in one | one branch, one run |
| Hours in the main repository's queue behind other pull requests | CI on the fork, where jobs start within seconds |
| IFC validation and the catalogs failed in CI, each a new run | `check.py`: both take minutes here |
| A fix moved some lines, and the catalogs' line numbers with them | `check.py` after every change |
| Linux runners shut down (exit code 143) while compiling | swap, and the unit tests compiled by themselves |
| The fork's first run built everything: Windows reached its two hours | `fork_ci.py cache` first |
| The Linux job took two hours, the desktop's tests waiting for the core's | two jobs, as on Windows |
| A test that waits 10 seconds for the graphics card failed on a slow runner | say so, fix the test; don't change the branch for it |

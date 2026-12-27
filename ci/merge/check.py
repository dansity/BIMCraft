#!/usr/bin/env python3
"""Everything CI checks that this machine can, before a push (docs/areas/merging.md).

  check.py          formatting, translation catalogs, Clippy, the agent docs: minutes, after every change, however small
  check.py full     also every test, the hostile sweeps, the random-edit oracles, the core without LAZ, IFC validation and Rune: before
                    a branch goes to CI

Each check's output is in <target>/check/<name>.log. What a full run passed is noted there, and fork_ci.py asks for it. The commands
come from .github/workflows/ci.yml where they can, so the two don't drift apart.
"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
TARGET = os.path.abspath(os.environ.get("CARGO_TARGET_DIR", os.path.join(ROOT, "target")))
LOGS = os.path.join(TARGET, "check")
FAST = ["--config", "ci/fast-build.toml"]
CI = open(os.path.join(ROOT, ".github/workflows/ci.yml")).read()
CORES = os.cpu_count() or 4
results = {}


def note(name, code, seconds, extra=""):
    results[name] = code == 0
    print(f"{'pass' if code == 0 else 'FAIL'}  {name}  {seconds:.0f}s  {extra}", flush=True)
    if code:
        print(f"      {os.path.join(LOGS, name)}.log", flush=True)


def counted(name):
    with open(os.path.join(LOGS, name + ".log"), errors="replace") as f:
        t = f.read()
    ends = re.findall(r"^test result: .*? (\d+) passed; (\d+) failed", t, re.M)
    failed = re.findall(r"^test (.*) \.\.\. FAILED$", t, re.M)
    return (f"{sum(int(p) for p, _ in ends)} tests passed" if ends else "") + ("; failed: " + ", ".join(failed[:8]) if failed else "")


def step(name, *cmd, cwd=ROOT, env=None):
    """One command, by itself."""
    t = time.time()
    with open(os.path.join(LOGS, name + ".log"), "w") as f:
        code = subprocess.call(cmd, cwd=cwd, env={**os.environ, **(env or {})}, stdout=f, stderr=subprocess.STDOUT)
    note(name, code, time.time() - t, counted(name))
    return code == 0


def together(jobs):
    """Test programs side by side, never more threads than the machine has cores. A job: name, threads, command, folder, environment."""
    waiting, running, free = sorted(jobs, key=lambda j: -j[1]), [], CORES
    while waiting or running:
        for j in list(waiting):
            name, threads, cmd, cwd, env = j
            if min(threads, CORES) <= free:
                f = open(os.path.join(LOGS, name + ".log"), "w")
                p = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **env}, stdout=f, stderr=subprocess.STDOUT)
                running.append((name, min(threads, CORES), p, f, time.time()))
                free -= min(threads, CORES)
                waiting.remove(j)
        for r in list(running):
            name, threads, p, f, t = r
            if p.poll() is not None:
                f.close()
                note(name, p.returncode, time.time() - t, counted(name))
                free += threads
                running.remove(r)
        time.sleep(0.5)


def quick():
    step("format", "cargo", "fmt", "--check")
    step("catalogs", "cargo", "i18n", "check", ROOT)  # the root: a shared target folder makes it read another checkout's
    step("clippy", "cargo", "clippy", "--workspace", "--all-targets", *FAST, "--", "-D", "warnings")
    step("agent-docs", "cargo", "test", *FAST, "-p", "bimcraft-core", "--test", "agent_docs")
    step("discord", sys.executable, "ci/discord_release.py", "--self-test")
    names = [p["name"] for p in json.loads(subprocess.check_output(["cargo", "metadata", "--no-deps", "--format-version", "1"], cwd=ROOT))["packages"]]
    built = open(os.path.join(ROOT, "ci/fast-build.toml")).read()
    missing = [n for n in names if f"\n[profile.dev.package.{n}]" not in built]
    if missing:
        results["fast-build"] = False
        print(f"FAIL  ci/fast-build.toml does not name {', '.join(missing)}")
    if shutil.which("shellcheck"):
        step("shellcheck", "sh", "-c", "find packaging -name '*.sh' -print0 | xargs -0 shellcheck")
    if shutil.which("actionlint"):
        step("actionlint", "actionlint")
    for tool in ("shellcheck", "actionlint"):
        if not shutil.which(tool):
            print(f"skip  {tool}: not installed here, CI runs it")


def tests():
    if "wasm32-unknown-unknown" in subprocess.run(["rustup", "target", "list", "--installed"], capture_output=True, text=True).stdout:
        plugin = "crates/plugin/tests/sample-plugin/Cargo.toml"
        step("sample-plugin", "cargo", "build", "--manifest-path", plugin, "--target", "wasm32-unknown-unknown", "--release")
    else:
        print("skip  sample-plugin: `rustup target add wasm32-unknown-unknown` lets its tests run here")
    t = time.time()
    with open(os.path.join(LOGS, "build.log"), "w") as f:
        made = subprocess.run(["cargo", "test", "--workspace", *FAST, "--no-run", "--message-format=json"], cwd=ROOT, stdout=subprocess.PIPE, stderr=f, text=True)
    note("build", made.returncode, time.time() - t)
    if made.returncode:
        return
    slow = re.findall(r"--skip (\S+?)(?=[ '])", re.search(r"^  SLOW_TESTS: (.*)$", CI, re.M).group(1))
    sweep, oracles = [s for s in slow if "hostile" in s], [s for s in slow if "hostile" not in s]
    jobs = []
    for line in made.stdout.splitlines():
        m = json.loads(line) if line.startswith("{") else {}
        if m.get("reason") != "compiler-artifact" or not m.get("executable") or not m["profile"]["test"]:
            continue
        folder = os.path.dirname(m["manifest_path"])
        package, target = os.path.basename(folder), m["target"]
        env = {"CARGO_MANIFEST_DIR": folder}
        if package == "core" and "lib" in target["kind"]:
            half = max(2, CORES // 2)
            jobs.append(("core", half, [m["executable"], f"--test-threads={half}", *[x for s in slow for x in ("--skip", s)]], folder, env))
            jobs += [(f"sweep-{i}", 1, [m["executable"], *sweep], folder, {**env, "SWEEP_SHARD": f"{i}/4"}) for i in range(4)]
            jobs.append(("oracles", min(4, len(oracles) + 1), [m["executable"], *oracles], folder, env))
        else:
            many = max(2, CORES // 2 - 1) if package == "ui-egui" and "lib" in target["kind"] else 2
            jobs.append((f"{package}-{target['name']}-{target['kind'][0]}", many, [m["executable"], f"--test-threads={many}"], folder, env))
    together(jobs)
    step("doc-tests", "cargo", "test", *FAST, "--workspace", "--doc")


def ifc():
    """The files CI's IFC job writes, by its own commands, and its validation."""
    cli = os.path.join(TARGET, "debug", "bimcraft-cli")
    if not step("cli", "cargo", "build", *FAST, "-p", "bimcraft-cli"):
        return
    python = os.path.join(LOGS, "ifc-venv", "bin", "python")
    if not os.path.exists(python):
        subprocess.run([sys.executable, "-m", "venv", os.path.dirname(os.path.dirname(python))], check=True)
    wanted = re.search(r"pip install (ifcopenshell==\S+) (\S+)", CI)
    pip = [python, "-m", "pip", "install", "-q", "--disable-pip-version-check"]
    if subprocess.run([*pip, wanted.group(1), wanted.group(2)], capture_output=True).returncode:
        print(f"note  no {wanted.group(1)} for this Python: validating with the newest there is")
        subprocess.run([*pip, "ifcopenshell", wanted.group(2)], check=True)
    job = CI[CI.index("name: IFC (IfcOpenShell)") :]
    writes = re.findall(r"^ +cargo run .*? -p bimcraft-cli -- (.*)$", job, re.M)
    check = re.search(r"run: python (ci/validate_ifc\.py .*)$", job, re.M).group(1)
    with tempfile.TemporaryDirectory() as d:
        os.symlink(os.path.join(ROOT, "ci"), os.path.join(d, "ci"))
        script = "set -e\n" + "\n".join(f'"{cli}" {w} >/dev/null' for w in writes) + f'\n"{python}" {check}\n'
        step("ifc", "bash", "-c", script, cwd=d)


def full():
    tests()
    ifc()
    # As CI's job "Core without LAZ": the unit tests take 13 GB to compile, so nothing else is built beside them.
    without = ["-p", "bimcraft-core", "--no-default-features"]
    step("no-laz-clippy", "cargo", "clippy", *without, "--all-targets", *FAST, "--", "-D", "warnings")
    step("no-laz-tests", "cargo", "test", *FAST, *without, "cloud")
    rune = {"CARGO_TARGET_DIR": os.path.join(TARGET, "rune")}
    where = os.path.join(ROOT, "crates", "ui-rune")
    step("rune-format", "cargo", "fmt", "--check", cwd=where, env=rune)
    step("rune-clippy", "cargo", "clippy", "--locked", "--all-targets", "--", "-D", "warnings", cwd=where, env=rune)
    step("rune-tests", "cargo", "test", "--locked", "--no-fail-fast", cwd=where, env=rune)


def files(commit):
    """A name for the files of `commit` the full check is about: all but the workflows, these tools and the write-ups, which the quick one covers."""
    listed = subprocess.check_output(["git", "ls-tree", "-r", "--full-tree", commit], cwd=ROOT, text=True).splitlines()
    kept = [line for line in listed if not line.split("\t", 1)[1].startswith((".github/", "ci/merge/", "docs/areas/", "AGENTS.md"))]
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()


def main():
    if sys.argv[1:] not in ([], ["full"]):
        sys.exit(__doc__)
    os.makedirs(LOGS, exist_ok=True)
    start = time.time()
    tree = lambda: files("HEAD")
    clean = lambda: not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()
    before = tree() if clean() else None
    quick()
    if sys.argv[1:] and all(results.values()):
        full()
    elif sys.argv[1:]:
        print("the tests are not run until these pass")
    good = all(results.values())
    print(f"{'ALL PASS' if good else 'NOT READY'} in {(time.time() - start) / 60:.0f} min")
    if good and sys.argv[1:]:
        if before and clean() and tree() == before:
            common = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, text=True).strip()
            os.makedirs(os.path.join(common, "merge-prs"), exist_ok=True)
            with open(os.path.join(common, "merge-prs", "checked"), "a") as f:
                f.write(before + "\n")
            print("noted as checked: fork_ci.py may run it")
        else:
            print("not noted as checked: commit first, and leave the files alone while it runs")
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Run a heavy command when the machine has room for it: two at a time over all worktrees and agents, first come first served.

  slot.py cargo test -p bimcraft-core          waits for its turn, runs it, ends with its exit code

BIMCRAFT_SLOTS sets how many run at once (2: the engine's unit tests take 13 GB to compile). It refuses to start with less than 25 GB
of disk free. See docs/areas/merging.md.
"""
import fcntl, os, shutil, subprocess, sys, time

LEAST_GB = 25


def alive(ticket):
    try:
        os.kill(int(ticket.split("-")[1]), 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        sys.exit(__doc__)
    common = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
    here = os.path.join(common, "merge-prs", "slots")
    queue = os.path.join(here, "queue")
    os.makedirs(queue, exist_ok=True)
    slots, start = max(1, int(os.environ.get("BIMCRAFT_SLOTS", "2"))), time.time()
    mine = f"{time.time_ns()}-{os.getpid()}"  # a ticket, named by the time it came
    open(os.path.join(queue, mine), "w").close()
    held = None
    try:
        while held is None:
            for ticket in sorted(os.listdir(queue)):
                if ticket == mine or alive(ticket):
                    break
                os.remove(os.path.join(queue, ticket))  # who waited there is gone
            if ticket == mine:
                for i in range(slots):
                    f = open(os.path.join(here, f"{i}.lock"), "w")
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # let go by the system when this ends, however it ends
                        held = f
                        break
                    except OSError:
                        f.close()
            if held is None:
                time.sleep(2)
    finally:
        os.remove(os.path.join(queue, mine))
    free = shutil.disk_usage(common).free / 1e9
    if free < LEAST_GB:
        sys.exit(f"slot: only {free:.0f} GB of disk free: delete the build folders of finished groups first")
    print(f"slot: waited {time.time() - start:.0f}s", file=sys.stderr, flush=True)
    sys.exit(subprocess.call(sys.argv[1:]))


if __name__ == "__main__":
    main()

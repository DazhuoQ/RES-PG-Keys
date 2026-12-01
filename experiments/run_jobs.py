"""Run a job file in parallel, one fresh process per job (respg/run.py).

Each line of JOBS is "dataset<TAB>target<TAB>method<TAB>limit". A job runs
pinned (taskset) to one CPU of --cpus, a CP-SAT job to eight, so that runs
do not share cores; the paper's runs used CPUs 0-43 of a 48-core machine.
Results go to RESULTS/<dataset>/<target>_<method>.jsonl; jobs with a
non-empty result file are skipped, so an interrupted run can be resumed.

Usage: python -m experiments.run_jobs DATA JOBS RESULTS [--cpus 0-43]
"""
import argparse
import os
import subprocess
import sys
import time


def cpu_list(spec):
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data")
    ap.add_argument("jobs")
    ap.add_argument("results")
    ap.add_argument("--cpus", default=f"0-{os.cpu_count() - 1}")
    a = ap.parse_args()
    pending = []
    for line in open(a.jobs):
        ds, t, m, limit = line.rstrip("\n").split("\t")
        os.makedirs(f"{a.results}/{ds}", exist_ok=True)
        out = f"{a.results}/{ds}/{t}_{m}.jsonl"
        if not (os.path.exists(out) and os.path.getsize(out) > 0):
            pending.append((ds, t, m, limit, out))
    print(len(pending), "jobs to run", flush=True)
    free, running = cpu_list(a.cpus), {}
    while pending or running:
        for p, (cs, job) in list(running.items()):
            if p.poll() is not None:
                del running[p]
                free += cs
        while pending:
            need = 8 if pending[0][2] == "CP-SAT" else 1
            if len(free) < need:
                break
            ds, t, m, limit, out = pending.pop(0)
            cs, free = free[:need], free[need:]
            cmd = ["taskset", "-c", ",".join(map(str, cs)), sys.executable, "-m", "respg.run",
                   a.data, ds, t, m, out, "--limit", limit]
            running[subprocess.Popen(cmd, stdin=subprocess.DEVNULL)] = (cs, (ds, t, m))
        time.sleep(1)


if __name__ == "__main__":
    main()

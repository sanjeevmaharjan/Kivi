#!/usr/bin/env python3
"""kivi_parallel_grid_runner.py — Scalable Grid Exploration for Kivi Fig. 4.

Runs a case's full sweep grid (the same enumeration a sequential
`kivi_runner.py -c <case> -a` run walks) with three improvements:

1. Parallel job runner — each setup is verified by an isolated worker
   process (kivi_setup_worker.py) in its own scratch directory, so N
   setups run at once. The stock verifier builds pan in the current
   directory and writes fixed .pml names into a shared temp dir, which
   is why the stock sweep is sequential (see the "improved as using
   multi-core" TODO in verifier_operator.py). Completed setups are kept
   in a resumable results cache under the workroot, so an interrupted
   run restarts where it stopped. --mem-cap-mb gives each setup an
   address-space cap; a setup that trips it fails fast, and with
   --fallback-bitstate-mb it is retried under bitstate and labelled
   bitstate-fallback in the results.

2. Memory-bounded search (optional, --bitstate-mb M) — pan is compiled
   with -DBITSTATE and its hash array is capped at M megabytes (-M).
   Honest labelling: a violation found under bitstate is real; a
   "non-violation" is approximate, not a proof.

3. Adaptive refinement (optional, --adaptive) — measure a coarse grid
   first, then measure only cells on or near a verdict boundary, and
   infer the rest from unanimous measured neighbours. Inferred cells
   are labelled in the map CSV and are NOT written to the verdicts CSV,
   so coverage/agreement metrics only ever count measured cells.

Outputs (prefix from --out):
  <out>-verdicts.csv  measured cells only, comparator-ready
                      (same columns as kivi-fig4-parse-log.py output)
  <out>-results.csv   per-setup detail: seconds, peak child RSS, mode
  <out>-map.csv       adaptive mode only: every grid cell, with
                      decided_by = measured | inferred

Usage:
  # validation first: a handful of cells
  python3 kivi_parallel_grid_runner.py --repo ~/Projects/Kivi --case c8 \
      --cells 0,1,1 0,1,4 1,3,4 --jobs 3 --out trial-c8

  # full C8 grid, pool sized from a memory budget
  python3 kivi_parallel_grid_runner.py --repo ~/Projects/Kivi --case c8 \
      --jobs 0 --mem-budget-mb 16000 --out improved-c8

  # memory-bounded full grid
  python3 kivi_parallel_grid_runner.py --repo ~/Projects/Kivi --case c8 \
      --jobs 6 --bitstate-mb 256 --out improved-c8-bitstate

  # adaptive map (fewest SPIN runs)
  python3 kivi_parallel_grid_runner.py --repo ~/Projects/Kivi --case c8 \
      --jobs 6 --adaptive --out improved-c8-adaptive
"""

import argparse
import csv
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor


def key_columns(nodes_count, d_count):
    ncols = ["N"] if nodes_count == 1 else ["N%d" % (i + 1) for i in range(nodes_count)]
    pcols = ["P"] if d_count == 1 else ["P%d" % (i + 1) for i in range(d_count)]
    return ncols + pcols


def cell_key(setup):
    return tuple(setup["nodes"]) + tuple(setup["d"])


def list_setups(worker, repo, case, scale):
    cmd = [sys.executable, worker, "--repo", repo, "--case", case,
           "--scale", str(scale), "--list"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("worker --list failed: %s" % (proc.stdout + proc.stderr)[-2000:])
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    return data["setups"]


def _run_worker_once(worker, repo, case, scale, setup, workroot,
                     bitstate_mb, timeout, mem_cap_mb, suffix=""):
    workdir = os.path.join(workroot, "w%d%s" % (setup["index"], suffix))
    cmd = [sys.executable, worker, "--repo", repo, "--case", case,
           "--scale", str(scale),
           "--index", str(setup["index"]), "--workdir", workdir]
    if bitstate_mb > 0:
        cmd += ["--bitstate-mb", str(bitstate_mb)]
    if mem_cap_mb > 0:
        cmd += ["--mem-cap-mb", str(mem_cap_mb)]
    start = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout if timeout > 0 else None)
        line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        result = json.loads(line)
    except subprocess.TimeoutExpired:
        result = {"error": "setup timeout after %ds" % timeout}
    except Exception as e:
        result = {"error": "%s: %s" % (type(e).__name__, e)}
    result.setdefault("index", setup["index"])
    result.setdefault("nodes", setup["nodes"])
    result.setdefault("d", setup["d"])
    result["wall_seconds"] = round(time.time() - start, 2)
    result["workdir"] = workdir
    return result


def run_one(worker, repo, case, scale, setup, workroot, bitstate_mb, timeout,
            mem_cap_mb=0, fallback_mb=0, done_dir=None, resume=True):
    cache_file = (os.path.join(done_dir, "%d.json" % setup["index"])
                  if done_dir else None)
    if resume and cache_file and os.path.exists(cache_file):
        try:
            with open(cache_file) as f:
                cached = json.load(f)
            if "verdict" in cached:
                cached["resumed"] = True
                cached.setdefault("workdir", os.path.join(
                    workroot, "w%d" % setup["index"]))
                return cached
        except (OSError, ValueError):
            pass
    result = _run_worker_once(worker, repo, case, scale, setup, workroot,
                              bitstate_mb, timeout, mem_cap_mb)
    # Memory-bounded fallback (slide 17, change 2): a setup whose exact run
    # exhausts memory is retried under bitstate. The cell's mode in the
    # results file says so, and a fallback "non-violation" is approximate.
    # The retry drops the address-space cap: bitstate's own bound is the
    # hash-array cap (-M), which is the allocation that matters there.
    if result.get("memory_exhaustion") and fallback_mb > 0 and bitstate_mb == 0:
        fb = _run_worker_once(worker, repo, case, scale, setup, workroot,
                              fallback_mb, timeout, 0, suffix="-fb")
        if "verdict" in fb:
            fb["mode"] = "bitstate-fallback-%dMB" % fallback_mb
            fb["fallback_from"] = result.get("error", "memory exhaustion")
            result = fb
    if "verdict" in result and cache_file:
        os.makedirs(done_dir, exist_ok=True)
        with open(cache_file, "w") as f:
            json.dump({k: v for k, v in result.items() if k != "workdir"}, f)
    return result


def run_pool(worker, repo, case, scale, setups, workroot, jobs, bitstate_mb,
             timeout, keep, mem_cap_mb=0, fallback_mb=0, done_dir=None,
             resume=True):
    results = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(run_one, worker, repo, case, scale, s, workroot,
                               bitstate_mb, timeout, mem_cap_mb, fallback_mb,
                               done_dir, resume): s for s in setups}
        done = 0
        for fut in futures:
            pass  # keep submission order simple; collect below
        for fut in list(futures):
            r = fut.result()
            results[r["index"]] = r
            done += 1
            if not keep and "error" not in r:
                shutil.rmtree(r["workdir"], ignore_errors=True)
            if done % 50 == 0 or done == len(setups):
                print("  ... %d/%d setups done" % (done, len(setups)), flush=True)
    return results


def auto_pool_size(worker, repo, case, scale, setups, workroot, budget_mb,
                   bitstate_mb, timeout, mem_cap_mb=0, fallback_mb=0,
                   done_dir=None, resume=True):
    """Probe the smallest / median / largest setups, size the pool from the
    largest peak RSS seen: jobs = floor(budget / peak_rss), at least 1,
    at most the CPU count. Mirrors the scoreboard rule
    (pool = floor(16000 / peak RSS)) with a conservative probe."""
    ordered = sorted(setups, key=lambda s: sum(s["nodes"]) + sum(s["d"]))
    probes = [ordered[0], ordered[len(ordered) // 2], ordered[-1]]
    seen = []
    probe_results = {}
    for s in probes:
        r = run_one(worker, repo, case, scale, s, workroot, bitstate_mb,
                    timeout, mem_cap_mb, fallback_mb, done_dir, resume)
        probe_results[r["index"]] = r
        if "error" not in r:
            shutil.rmtree(r["workdir"], ignore_errors=True)
            if r.get("peak_child_rss_mb"):
                seen.append(r["peak_child_rss_mb"])
    if not seen:
        jobs = min(4, os.cpu_count() or 1)
        print("Auto pool: probes gave no RSS reading; using %d jobs." % jobs)
        return jobs, probe_results
    peak = max(seen)
    jobs = max(1, int(math.floor(budget_mb / peak)))
    jobs = min(jobs, os.cpu_count() or jobs)
    print("Auto pool: probe peak RSS %.0f MB, budget %d MB -> %d jobs."
          % (peak, budget_mb, jobs))
    return jobs, probe_results


def adaptive_phases(setups, coarse_step):
    """Return (axes, coords, grid): per-column sorted values, per-cell axis
    coordinates, and a lookup from value-tuple to setup."""
    cols = list(zip(*[cell_key(s) for s in setups]))
    axes = [sorted(set(c)) for c in cols]
    pos = [{v: i for i, v in enumerate(axis)} for axis in axes]
    grid = {}
    coords = {}
    for s in setups:
        k = cell_key(s)
        grid[k] = s
        coords[k] = tuple(pos[i][k[i]] for i in range(len(k)))
    by_coord = {coords[k]: k for k in grid}

    def neighbours(k):
        c = coords[k]
        out = []
        for ax in range(len(c)):
            for delta in (-1, 1):
                nc = list(c)
                nc[ax] += delta
                nk = by_coord.get(tuple(nc))
                if nk is not None:
                    out.append(nk)
        return out

    def coarse(k):
        c = coords[k]
        return all(c[ax] % coarse_step == 0 or c[ax] == len(axes[ax]) - 1
                   for ax in range(len(c)))

    return grid, neighbours, coarse


def main(argv):
    p = argparse.ArgumentParser(description="Parallel Kivi grid runner.")
    p.add_argument("--repo", required=True)
    p.add_argument("--case", default="c8")
    p.add_argument("--scale", type=int, default=10,
                   help="Sweep scale (kivi_runner.py -s). Default 10: the "
                        "Fig. 4 grids are only complete at scale >= 9.")
    p.add_argument("--worker", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "kivi_setup_worker.py"))
    p.add_argument("--jobs", type=int, default=0,
                   help="Parallel workers. 0 = size from --mem-budget-mb.")
    p.add_argument("--mem-budget-mb", type=int, default=16000)
    p.add_argument("--bitstate-mb", type=int, default=0,
                   help="> 0: memory-bounded bitstate mode, hash array cap MB.")
    p.add_argument("--mem-cap-mb", type=int, default=0,
                   help="> 0: per-setup address-space cap above the worker's "
                        "own footprint, MB. A setup that trips it fails fast "
                        "instead of swap-thrashing. Must stay above the "
                        "toolchain's needs (~200 MB for gcc on pan.c).")
    p.add_argument("--fallback-bitstate-mb", type=int, default=0,
                   help="> 0: a setup whose exact run exhausts memory is "
                        "retried under bitstate with this hash-array cap, "
                        "and labelled bitstate-fallback in the results.")
    p.add_argument("--no-resume", action="store_true",
                   help="Ignore the resumable results cache in the workroot "
                        "and re-verify every setup.")
    p.add_argument("--adaptive", action="store_true")
    p.add_argument("--coarse-step", type=int, default=2)
    p.add_argument("--cells", nargs="*", default=None,
                   help="Subset: value tuples like 1,3,4 (nodes..., pods...).")
    p.add_argument("--limit", type=int, default=0,
                   help="Run only the first N setups of the enumeration.")
    p.add_argument("--setup-timeout", type=int, default=0,
                   help="Per-setup timeout in seconds (0 = none, as baseline).")
    p.add_argument("--out", default=None)
    p.add_argument("--workroot", default=None)
    p.add_argument("--keep-workdirs", action="store_true")
    a = p.parse_args(argv)

    out_prefix = a.out or ("improved-%s" % a.case)
    workroot = a.workroot or os.path.join(
        os.getcwd(), "kivi-workers-%s" % a.case)
    os.makedirs(workroot, exist_ok=True)

    print("Listing setups for %s ..." % a.case, flush=True)
    setups = list_setups(a.worker, a.repo, a.case, a.scale)
    print("Grid: %d setups." % len(setups))
    if not setups:
        print("No setups enumerated — nothing to do.")
        return 1
    cols = key_columns(len(setups[0]["nodes"]), len(setups[0]["d"]))
    by_key = {cell_key(s): s for s in setups}

    if a.cells:
        wanted = []
        for c in a.cells:
            k = tuple(int(x) for x in c.split(","))
            if k not in by_key:
                print("Cell %s is not in the %s grid." % (c, a.case))
                return 1
            wanted.append(by_key[k])
        setups = wanted
    if a.limit > 0:
        setups = setups[:a.limit]

    jobs = a.jobs
    measured = {}   # key -> result dict
    t_start = time.time()

    # Resumable results cache (slide 17, change 1): completed setups are
    # stored per index under the workroot, keyed by a signature of the run
    # parameters that can change a verdict. A restarted run reuses them.
    sig = "%s-s%d-%s-fb%d" % (a.case, a.scale,
                             "exact" if a.bitstate_mb == 0
                             else "bitstate%d" % a.bitstate_mb,
                             a.fallback_bitstate_mb)
    done_dir = os.path.join(workroot, "done-" + sig)
    resume = not a.no_resume

    if jobs <= 0:
        jobs, probes = auto_pool_size(a.worker, a.repo, a.case, a.scale, setups,
                                      workroot, a.mem_budget_mb,
                                      a.bitstate_mb, a.setup_timeout,
                                      a.mem_cap_mb, a.fallback_bitstate_mb,
                                      done_dir, resume)
        for idx, r in probes.items():
            if "error" not in r:
                measured[cell_key(r)] = r

    if a.adaptive and not a.cells:
        grid, neighbours, coarse = adaptive_phases(
            list(by_key.values()), a.coarse_step)
        todo = [s for k, s in grid.items()
                if coarse(k) and cell_key(s) not in measured]
        print("Adaptive phase 1 (coarse): %d setups, %d jobs." % (len(todo), jobs))
        for idx, r in run_pool(a.worker, a.repo, a.case, a.scale, todo, workroot, jobs,
                               a.bitstate_mb, a.setup_timeout,
                               a.keep_workdirs, a.mem_cap_mb,
                               a.fallback_bitstate_mb, done_dir, resume).items():
            if "error" not in r:
                measured[cell_key(r)] = r
        phase = 2
        while True:
            cand = set()
            for k in grid:
                if k in measured:
                    continue
                mv = [measured[n]["verdict"] for n in neighbours(k) if n in measured]
                if len(set(mv)) > 1:
                    cand.add(k)
                    continue
                # boundary-adjacent: a measured neighbour whose own
                # measured neighbours disagree marks this cell as boundary
                for n in neighbours(k):
                    if n in measured:
                        nv = [measured[m]["verdict"] for m in neighbours(n)
                              if m in measured]
                        if len(set(nv)) > 1:
                            cand.add(k)
                            break
            if not cand:
                break
            todo = [grid[k] for k in sorted(cand)]
            print("Adaptive phase %d (boundary): %d setups." % (phase, len(todo)))
            for idx, r in run_pool(a.worker, a.repo, a.case, a.scale, todo, workroot,
                                   jobs, a.bitstate_mb, a.setup_timeout,
                                   a.keep_workdirs, a.mem_cap_mb,
                                   a.fallback_bitstate_mb, done_dir, resume).items():
                if "error" not in r:
                    measured[cell_key(r)] = r
            phase += 1
        # Inference + mop-up until every cell is decided.
        inferred = {}
        while True:
            progress = False
            for k in grid:
                if k in measured or k in inferred:
                    continue
                mv = {measured[n]["verdict"] for n in neighbours(k) if n in measured}
                iv = {inferred[n] for n in neighbours(k) if n in inferred}
                vals = mv | iv
                if len(vals) == 1 and (mv or iv):
                    inferred[k] = next(iter(vals))
                    progress = True
            leftover = [k for k in grid if k not in measured and k not in inferred]
            if not leftover:
                break
            if not progress:
                todo = [grid[k] for k in sorted(leftover)]
                print("Adaptive mop-up: measuring %d undecided setups." % len(todo))
                for idx, r in run_pool(a.worker, a.repo, a.case, a.scale, todo, workroot,
                                       jobs, a.bitstate_mb, a.setup_timeout,
                                       a.keep_workdirs, a.mem_cap_mb,
                                       a.fallback_bitstate_mb, done_dir,
                                       resume).items():
                    if "error" not in r:
                        measured[cell_key(r)] = r
        print("Adaptive done: %d measured, %d inferred."
              % (len(measured), len(inferred)))
    else:
        todo = [s for s in setups if cell_key(s) not in measured]
        print("Running %d setups with %d jobs%s ..."
              % (len(todo), jobs,
                 " (bitstate %d MB)" % a.bitstate_mb if a.bitstate_mb > 0 else ""))
        results = run_pool(a.worker, a.repo, a.case, a.scale, todo, workroot, jobs,
                           a.bitstate_mb, a.setup_timeout, a.keep_workdirs,
                           a.mem_cap_mb, a.fallback_bitstate_mb, done_dir, resume)
        errors = {i: r for i, r in results.items() if "error" in r}
        for idx, r in results.items():
            if "error" not in r:
                measured[cell_key(r)] = r
        if errors:
            print("WARNING: %d setups errored (excluded from verdicts):"
                  % len(errors))
            for i, r in sorted(errors.items())[:10]:
                print("  index %d: %s" % (i, r["error"]))
        # keep error rows for the results file
        for i, r in errors.items():
            measured.setdefault(cell_key(r), r)

    wall = round(time.time() - t_start, 2)

    verdict_rows = sorted(k for k, r in measured.items() if "error" not in r)
    with open(out_prefix + "-verdicts.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols + ["verdict"])
        for k in verdict_rows:
            w.writerow(list(k) + [measured[k]["verdict"]])

    with open(out_prefix + "-results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols + ["verdict", "seconds", "wall_seconds",
                           "peak_child_rss_mb", "mode", "failure_types",
                           "resumed", "error"])
        for k in sorted(measured):
            r = measured[k]
            w.writerow(list(k) + [r.get("verdict", ""), r.get("seconds", ""),
                                  r.get("wall_seconds", ""),
                                  r.get("peak_child_rss_mb", ""),
                                  r.get("mode", ""),
                                  ";".join(r.get("failure_types", [])),
                                  "yes" if r.get("resumed") else "",
                                  r.get("error", "")])

    if a.adaptive and not a.cells:
        with open(out_prefix + "-map.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols + ["verdict", "decided_by"])
            for k in sorted(by_key):
                if k in measured and "error" not in measured[k]:
                    w.writerow(list(k) + [measured[k]["verdict"], "measured"])
                elif k in inferred:
                    w.writerow(list(k) + [inferred[k], "inferred"])

    n_v = sum(1 for k in verdict_rows if measured[k]["verdict"] == "violation")
    n_resumed = sum(1 for r in measured.values() if r.get("resumed"))
    rss = [r["peak_child_rss_mb"] for r in measured.values()
           if r.get("peak_child_rss_mb")]
    print()
    print("Done in %.2f s wall-clock." % wall)
    print("Measured: %d setups (%d violation, %d non-violation)."
          % (len(verdict_rows), n_v, len(verdict_rows) - n_v))
    if n_resumed:
        print("Resumed from cache: %d setups (not re-verified)." % n_resumed)
    if rss:
        print("Peak child RSS: median %.0f MB, max %.0f MB -> "
              "pool at 16000 MB budget: %d."
              % (statistics.median(rss), max(rss),
                 max(1, int(16000 // statistics.median(rss)))))
    print("Wrote %s-verdicts.csv and %s-results.csv." % (out_prefix, out_prefix))
    if a.adaptive and not a.cells:
        print("Wrote %s-map.csv (measured + inferred)." % out_prefix)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

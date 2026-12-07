#!/usr/bin/env python3
"""kivi_setup_worker.py — verify ONE setup from a Kivi sweep grid, in isolation.

Why this exists: the stock verifier is strictly sequential and cannot be
parallelised in-process. `verify_one_topology` writes fixed filenames
(main.pml, config.pml, ...) into one shared temp dir, then runs
`spin -a`, `gcc` (pan.c -> ./pan) and `./pan` in the *current* directory.
Two setups running at once in one checkout would overwrite each other's
models, pan binaries and trail files. This worker gives one setup its own
scratch directory (with symlinks back to the real repo for `kivi/` and
`libs/`), runs the stock code paths there, and prints one JSON line with
the verdict. `kivi_parallel_grid_runner.py` runs many of these at once.

The setup list is the sweep's own enumeration (`finding_smallest_scale`),
so index i here is exactly the i-th setup of a sequential `-a` run, in the
same sorted order.

Usage:
  python3 kivi_setup_worker.py --repo /path/to/Kivi --case c8 --list
  python3 kivi_setup_worker.py --repo /path/to/Kivi --case c8 --index 123 \
      --workdir /tmp/kivi-workers/w123 [--bitstate-mb 256]

Output: exactly one JSON object on the last line of stdout.
Exit code 0 = verdict produced; 3 = error (JSON line carries "error").
"""

import argparse
import json
import os
import resource
import shutil
import sys
import time


def parse_own_args(argv):
    p = argparse.ArgumentParser(description="Verify one Kivi grid setup.")
    p.add_argument("--repo", required=True, help="Path to the Kivi repo checkout.")
    p.add_argument("--case", required=True, help="External case id: c1..c8.")
    p.add_argument("--scale", type=int, default=10,
                   help="Scale argument, as in kivi_runner.py -s. Default 10: "
                        "the Fig. 4 grids need scale >= 9 (the deployment cap "
                        "is scale*8, which truncates the C8 grid below that — "
                        "at the stock default of 3 the C8 grid silently "
                        "shrinks to 264 of 1,764 setups).")
    p.add_argument("--index", type=int, default=None,
                   help="Setup index in the sweep enumeration.")
    p.add_argument("--list", action="store_true",
                   help="List all setups as JSON and exit.")
    p.add_argument("--workdir", default=None,
                   help="Scratch dir for this setup (created if missing).")
    p.add_argument("--bitstate-mb", type=int, default=0,
                   help="If > 0, verify with SPIN bitstate hashing and a hash "
                        "array capped at this many MB (memory-bounded mode).")
    p.add_argument("--mem-cap-mb", type=int, default=0,
                   help="If > 0, cap the address space available above this "
                        "worker's own footprint at this many MB (RLIMIT_AS), "
                        "so a pan run that would exhaust RAM fails fast "
                        "instead of swap-thrashing. The runner can then "
                        "retry the setup under bitstate.")
    return p.parse_args(argv)


_WORKDIR = None  # set in main(); lets the top-level handler scan the log


def log_shows_memory_exhaustion(workdir):
    """True if any subprocess in this run hit the memory cap / OOM.

    Markers land in the worker's kivi.log via pan's and gcc's stderr:
    'virtual memory exhausted' (gcc, RLIMIT_AS), 'Cannot allocate memory',
    'out of memory' (pan's emalloc). If any appear, the verdict — even a
    clean one — is untrustworthy, because a starved pan can die mid-search
    and the stock parser reads that as 'no failure'.
    """
    try:
        with open(os.path.join(workdir, "kivi.log"), errors="ignore") as f:
            tail = f.read()[-262144:].lower()
    except OSError:
        return False
    return any(m in tail for m in ("virtual memory exhausted",
                                   "cannot allocate memory",
                                   "out of memory"))


def setup_workdir(repo, workdir):
    """Create the scratch dir: symlinks to the repo's code, real temp/results."""
    os.makedirs(workdir, exist_ok=True)
    # generate_dir() mkdirs one level at a time and assumes temp/ exists.
    os.makedirs(os.path.join(workdir, "temp"), exist_ok=True)
    os.makedirs(os.path.join(workdir, "results"), exist_ok=True)
    kivi_link = os.path.join(workdir, "kivi")
    if not os.path.lexists(kivi_link):
        os.symlink(os.path.join(repo, "kivi"), kivi_link)
    libs_link = os.path.join(workdir, "libs")
    if not os.path.lexists(libs_link):
        repo_libs = os.path.join(repo, "libs")
        if os.path.isdir(repo_libs):
            os.symlink(repo_libs, libs_link)
        else:
            # Repo has no libs/ (install.sh not run): point at system spin.
            spin = shutil.which("spin")
            if spin is None:
                raise RuntimeError("no libs/ in repo and no spin on PATH")
            spin_dir = os.path.join(workdir, "libs", "Spin", "Src")
            os.makedirs(spin_dir, exist_ok=True)
            os.symlink(spin, os.path.join(spin_dir, "spin"))


def main(argv):
    global _WORKDIR
    own = parse_own_args(argv)
    repo = os.path.abspath(own.repo)
    workdir = os.path.abspath(own.workdir) if own.workdir else os.path.join(
        "/tmp", "kivi-worker-%s-%s" % (own.case, own.index))
    _WORKDIR = workdir
    setup_workdir(repo, workdir)

    # kivi/util.py parses sys.argv at import time. Rewrite it to look like a
    # stock sweep invocation, with the log going to a per-worker file so
    # stdout stays clean for the JSON result line.
    kivi_argv = ["kivi_runner.py", "-c", own.case, "-a",
                 "-lf", os.path.join(workdir, "kivi.log")]
    if own.bitstate_mb > 0:
        # Bitstate: compile pan with -DBITSTATE; cap the hash array with
        # pan's -M<MB>. A violation found this way is real; a clean result
        # is approximate (bitstate can miss states), never a proof.
        kivi_argv += ["-pc", "DVECTORSZ=100000, DBITSTATE",
                      "-pr", "m100000, M%d" % own.bitstate_mb]
    sys.argv = kivi_argv

    sys.path.insert(0, repo)
    sys.path.insert(0, os.path.join(repo, "kivi"))
    os.chdir(workdir)

    from cases.case_generator import case_generator, case_id_external_to_internal
    from small_scale_finder import finding_smallest_scale, generate_case_json, str_setup
    from util import generate_dir
    from verifier_operator import VeriferOperator

    if own.case not in case_id_external_to_internal:
        print(json.dumps({"error": "unknown case id %r (use c1-c8)" % own.case}))
        return 3
    internal_id = case_id_external_to_internal[own.case]

    pml_base_path, result_base_path = generate_dir(workdir, internal_id, own.scale)
    template = case_generator(internal_id, own.scale, from_template=True)

    # Mirror main.py: the operator is constructed on the template first
    # (its __init__ converts intent names and adds the default intents),
    # then the sweep enumeration runs on that same object.
    operator = VeriferOperator(template, workdir, result_base_path,
                               pml_base_path, internal_id)
    all_setup, template = finding_smallest_scale(template, pml_base_path)

    def describe(setup):
        nodes = [setup["nodes"][k] for k in sorted(setup["nodes"], key=int)]
        pods = [setup["d"][k] for k in sorted(setup["d"], key=int)]
        return nodes, pods

    if own.list:
        out = []
        for i, s in enumerate(all_setup):
            nodes, pods = describe(s)
            out.append({"index": i, "nodes": nodes, "d": pods})
        print(json.dumps({"case": own.case, "count": len(out), "setups": out}))
        return 0

    if own.index is None or not (0 <= own.index < len(all_setup)):
        print(json.dumps({"error": "index %r out of range (0..%d)"
                          % (own.index, len(all_setup) - 1)}))
        return 3

    setup = all_setup[own.index]
    nodes, pods = describe(setup)
    json_config, _num_node, _num_pod = generate_case_json(template, setup)

    if own.mem_cap_mb > 0:
        vmhwm_kb = 0
        with open("/proc/self/status") as f:
            for ln in f:
                if ln.startswith("VmHWM:"):
                    vmhwm_kb = int(ln.split()[1])
                    break
        cap_bytes = vmhwm_kb * 1024 + own.mem_cap_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap_bytes, cap_bytes))

    start = time.time()
    failures = operator.verify_one_setup(json_config)
    seconds = round(time.time() - start, 2)

    if log_shows_memory_exhaustion(workdir):
        print(json.dumps({
            "index": own.index, "nodes": nodes, "d": pods,
            "error": "memory exhaustion during verification "
                     "(see kivi.log in the worker dir)",
            "memory_exhaustion": True}))
        return 3

    peak_child_kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    result = {
        "index": own.index,
        "setup": str_setup(setup),
        "nodes": nodes,
        "d": pods,
        "verdict": "violation" if failures else "non-violation",
        "failure_types": sorted({f[0] for f in failures if f and f[0]}),
        "seconds": seconds,
        "peak_child_rss_mb": round(peak_child_kb / 1024.0, 1),
        "mode": ("bitstate-%dMB" % own.bitstate_mb) if own.bitstate_mb > 0 else "exact",
        "workdir": workdir,
    }
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:  # never die silently: the runner needs the reason
        out = {"error": "%s: %s" % (type(e).__name__, e)}
        if _WORKDIR and log_shows_memory_exhaustion(_WORKDIR):
            out["memory_exhaustion"] = True
        print(json.dumps(out))
        sys.exit(3)

# Kivi: verifying your Kubernetes clusters

## Installation and Requirement

[Spin](https://github.com/nimble-code/Spin) (>=6.5.2)

Python (>=3.8)

### Script
We provide a script for easy installation. 
```
./install.sh
```
This is a simple script that has only been tested on Unix-like operating system. Pull requests are welcome.

### Manual
If the script does not work, you could do it manually as follows.
1. Create `libs`, `results` and `temp` directories under the root dir. 
2. Install [Spin](https://github.com/nimble-code/Spin) into `libs`. 
3. Install required libs by ```pip3 install -r requirements.txt```

Then you are good!


## Usage
```
cd bin

python3 kivi_runner.py [options]
```

### Option
```
usage: Kivi [-h] (-c CASE | -p PATH) [-s SCALE] [-cn] [-log] [-o] [-f FAST_FIND] [-a] [-v VERBOSE_LEVEL] [-r] [-to TIMEOUT] [-ig INTENTS_GROUP] [-pc PAN_COMPILE] [-pr PAN_RUNTIME] [-l]
            [-jf JSON_FILE_PATH] [-lf LOG_OUTPUT_FILE] [-fd FILE_DEBUG] [-si]

Kivi parameters.

optional arguments:
  -h, --help            show this help message and exit

Main parameters:
  -c CASE, --case CASE  Verify an existing case, entering a case name. We support c1-8.
  -p PATH, --path PATH  Verify from runtime configs, entering config path.
  -s SCALE, --scale SCALE
                        Choose a scale if use -c and -o. Default: 3 nodes.
  -cn, --case_non_violation
                        Decide if generate cases without violations if use -c. Default: False.

Verification parameters:
  -log, --input_logs    Get the input from run time logs
  -o, --original        Disable scaling algorithm and verify for the original configs (single topology without scaling algorithm).
  -f FAST_FIND, --fast_find FAST_FIND
                        When using scaling algorithm, increasing the scale faster instead of trying all the scales. Speed can be chosen from 0 to 3. With default 0 the original speed.
  -a, --all_violation   Find all violations (default: stop after finding one).
  -v VERBOSE_LEVEL, --verbose_level VERBOSE_LEVEL
                        Log level for generated examples. Smaller value means less hints in the examples.
  -r, --random          Enable the verifier to automatically try random seed for verification. If -to is not defined, the default timeout for each random number is 300sec.
  -to TIMEOUT, --timeout TIMEOUT
                        Timeout for each pan execuation.
  -ig INTENTS_GROUP, --intents_group INTENTS_GROUP
                        Defines how many intents to be verified at a time. Default is 0, meaning all intents are verified together.

Spin options:
  Options sent to pan or spin. All options need to be quoted and separated by comma without dash, e.g., 'm10000, n'

  -pc PAN_COMPILE, --pan_compile PAN_COMPILE
                        Options for pan compiler.
  -pr PAN_RUNTIME, --pan_runtime PAN_RUNTIME
                        Options for pan runtime.
  -l, --loop            Check if exists loop/oscillation using SPIN default implementation.

Other runtime parameters:
  -jf JSON_FILE_PATH, --json_file_path JSON_FILE_PATH
                        the file path to dump the intermediate JSON file of cluster setup.
  -lf LOG_OUTPUT_FILE, --log_output_file LOG_OUTPUT_FILE
                        stream the output to file. Need to specify a filename. Default: output to terminal
  -fd FILE_DEBUG, --file_debug FILE_DEBUG
                        store the intermediate files for debug purposes. Default is 0, meaning no file is written.

Simulation parameters:
  -si, --simulation     Simulation mode.
```

## Example
### Verifying pre-defined failure cases
We have prepared a few [failure cases](documents/failure_cases.md) for users to understand our system. 

To test on case [C3](documents/failure_cases.md#C3), you could run it with `-c` to select such case to verify. Other available pre-defined cases are `c[1-8]`. These cases have been introduced in Section 3 of [our paper](https://arxiv.org/abs/2311.02800). 
```
python3 kivi_runner.py -o -c c3
```
You can see the following minimal example demonstrating the traces that lead to the error `no feasible node!`:
```
Working on the intents: pod_always_schedulable 
========================
1 failure(s) are found!
-----Failure #1-----
Counterexample:
[0][CPU Change] CPU change 2 on pod 4, now 10, and node 3, now 46
[1][HPA] Need to rescale, pod number change from 5 to 6
[2][Deployment] Too few replicas, need to create 1
[3][Deployment] Adding a new pod 6 to deployment 1
[4][Scheduler - no_feasible_node] No feasible node!



Summary:
    1 failure(s) found!
    Violating intent(s): pod_always_schedulable 
    Elapsed time: 1.04 seconds
```
This shows a five-step example that leads to the issue: 1) CPU changes in a unit of 2 on pod 4; 2) HPA decides to scale up the number of pods to 6; 3/4) deployment controller compares the specReplica and running replica, and creates 1 replica; 5) Scheduler does not found any feasible node for this new pod. 

### Verifying according to real user input
We implemented a (preliminary) parser to parse the real configurations, logs and yamls. In particular, user can provide Kivi etheir 1) their configurations so we could verify before deployment, or 2) running cluster logs that we can verify as it is. We have prepared the example input for case [C3](documents/failure_cases.md#C3) for both ways. 

#### Verifying configurations before deployment
User need to provide their yamls (in `yaml/`) for deployment, config for HPA if applicable, their intents in `user_input/intents.json` and the cluster configs in `user_input/cluster_config.json`. To test using our prepared input, run this command, using `-p` to enter the path of the configs:
```
python3 kivi_runner.py -p ../examples/c3/configs -o
```
You will see a similar output that demonstrates the same minimal example. The major difference is that the example will show how the problem happen from scratch, starting with 0 replicas.

Note: user can remove the `-o` to enable the incremental scaling algorithm, which will explore all the possible topologies. Please refer to Section 4 in [our paper](https://arxiv.org/abs/2311.02800) to learn more about the incremental scaling algorithm.

#### Verifyng runtime logs
We have collected the logs (e.g., `kubectl get deployments`) from Kubernetes clusters that reproduced the C3 failure cases, which are stored in `examples/c3/logs/setup` folder. Additionally, user need to provide their intent in `user_input/intents.json`.  To verify the logs, run it with `-p` to enter the path of logs, and use `-log` to tell Kivi the inputs are logs. 
```
python3 kivi_runner.py -p ../examples/c3/logs -log
```
You will see a similar output that demonstrates the same minimal example.  

### Simulation mode
KIVI also provide a simulation mode to help debug cluster or help you understand configuration change before deployment. Intead of verifying for all possible execution path, simulation mode will randomly pick one path and generate a sequence of events for that path. Such path may not be a violation at all. To use simulation mode, use `-si` option. 
```
python3 kivi_runner.py -p ../examples/c3/logs -log -si
```
You will see a similar output as before. Because this example does not have much non-deterministic and hence execuation path is the same as the counterexample. 

## Scalable Grid Exploration

The stock verifier runs a Fig. 4 grid sweep strictly sequentially: it writes
fixed filenames (`main.pml`, `config.pml`, ...) into one shared temp dir and
builds `pan` in the current working directory, so two setups cannot run side
by side. This improvement makes the same sweep parallel, memory-bounded and
adaptive — same verdicts, a fraction of the time. Three changes, each usable
on its own:

### 1. Parallel grid runner

`bin/kivi_parallel_grid_runner.py` (with `bin/kivi_setup_worker.py`) runs the
sweep as a process pool. Each setup gets its own isolated scratch directory
(with symlinks back to the real repo for `kivi/` and `libs/`), so its model,
`pan` binary and trail files never collide with another setup's. The setup
list is the sweep's own enumeration, so setup *i* here is exactly the *i*-th
setup of a sequential `-a` run, in the same order.

```
# Full C8 grid, 8 workers (from anywhere; --repo points at this checkout)
python3 bin/kivi_parallel_grid_runner.py --repo /path/to/Kivi --case c8 --jobs 8 --out improved-c8
```

Useful options:

| Option | Meaning |
|---|---|
| `--repo PATH` | Path to this Kivi checkout (required) |
| `--case c1..c8` | Case to sweep |
| `--scale N` | Sweep scale (default 10). The Fig. 4 grids are only complete at scale ≥ 9; the stock `-s 3` gives only 264 of the 1,764 C8 setups |
| `--jobs N` | Parallel workers. `0` sizes the pool from `--mem-budget-mb` (default budget 16,000 MB): pool = floor(budget / median peak child RSS). Size from one tiny case run under `/usr/bin/time -v`, not from old logs |
| `--mem-cap-mb MB` | Per-setup address-space cap above the worker's own footprint. A setup that trips it fails fast instead of swap-thrashing. Must stay above the toolchain's needs (~200 MB for gcc on `pan.c`) |
| `--no-resume` | Ignore the resumable results cache and re-verify every setup |
| `--cells 0,1,3 0,5,1 ...` | Run only the listed setups (space-separated tuples: nodes..., pods...) |
| `--limit N` | Run only the first N setups of the enumeration |
| `--setup-timeout S` | Per-setup timeout in seconds (0 = none, as baseline) |
| `--out PREFIX` | Output prefix (default `improved-<case>`); `--workroot DIR` overrides the worker/cache directory |

**Resumable cache.** Completed setups are stored under the workroot, keyed by
a signature of the run parameters that can change a verdict. A killed run
restarts where it stopped, not from zero. A re-run with the same workroot
replays the cache — its wall-clock is meaningless as a benchmark; use
`--no-resume` (or a fresh `--workroot`) when timing a run.

**Outputs.** `<out>-verdicts.csv` (measured cells only, comparator-ready) and
`<out>-results.csv` (per-setup detail: seconds, peak child RSS, mode,
failure types, whether the row was resumed from cache).

### 2. Memory-bounded bitstate search

Exact SPIN keeps the full state space, with no bound on memory. Bitstate
mode compiles `pan` with `-DBITSTATE` and caps the state hash array with
`-M <MB>`, passed through Kivi's `-pc` / `-pr` flags:

```
# C8 grid under a 256 MB bitstate cap
python3 bin/kivi_parallel_grid_runner.py --repo /path/to/Kivi --case c8 --jobs 8 --bitstate-mb 256 --out improved-c8-bitstate
```

- A violation found under bitstate is real; a "clean" cell is approximate,
  not a proof — never present a bitstate-clean cell as a proven clean cell.
- `--fallback-bitstate-mb MB`: a setup whose exact run exhausts memory is
  retried under bitstate with this cap, and labelled `bitstate-fallback` in
  the results.
- Production configuration: `--mem-cap-mb 2000 --fallback-bitstate-mb 256
  --setup-timeout 1800` — a 2 GB cap, bitstate fallback, and a per-setup
  timeout as insurance.

### 3. Adaptive refinement

Grid verdicts change only at boundaries — interiors are uniform — so a full
grid re-measures the same answer hundreds of times. `--adaptive` measures a
coarse grid first (step 2, `--coarse-step`), then only cells on or near a
verdict boundary, and infers the rest from unanimous measured neighbours:

```
# C8 grid, adaptive: measure the boundary, infer the interiors
python3 bin/kivi_parallel_grid_runner.py --repo /path/to/Kivi --case c8 --jobs 8 --adaptive --out improved-c8-adaptive
```

Inferred cells are labelled `inferred` in `<out>-map.csv` (measured +
inferred, every grid cell) and are **never** written to the verdicts CSV —
coverage and agreement metrics count measured cells only.

### Comparing against a baseline

Parse a stock sequential sweep log into a verdicts CSV, then compare:

```
python3 kivi-fig4-parse-log.py c8-fixed.log fig4-c8-verdicts.csv
python3 kivi-fig4-compare-verdicts.py fig4-c8-verdicts.csv improved-c8-verdicts.csv
```

The comparator prints coverage, verdict agreement, and every disagreement.

### Measured results (20 GB AMD Ryzen 5 5500U laptop, SPIN 6.5.2)

Fig. 4 covers only C6 and C8, so the improvement is evaluated on those two
grids — C8 is the largest grid (1,764 setups), C6 the smallest (80 setups),
covering both grid shapes (two node types vs one). The mechanism is
driver-level and case-agnostic.

**C8 — Fig. 4 panels (a)–(d), 1,764 setups, baseline 3,792.18 s**

| Run | Wall-clock | Coverage | Agreement |
|---|---|---|---|
| Baseline (sequential) | 3,792.18 s | 1,764 / 1,764 | — (reference) |
| Exact parallel (8 jobs) | 934.92 s (4.06×) | 1,764 / 1,764 | 100.0% |
| Bitstate 256 MB (8 jobs) | 964.33 s | 1,764 / 1,764 | 100.0%, 0 missed violations |
| Production (2 GB cap + fallback) | 975.63 s | 1,764 / 1,764 | 100.0%, 0 fallbacks |
| Adaptive (8 jobs) | 628.86 s (6.03×) | 1,219 measured / 545 inferred | 100.0% measured |

Adaptive miss rate (all inferred cells checked against the baseline):
10 / 545 wrong (1.8%), all in the safe direction (clean cells inferred as
violations); 0 missed violations. Bitstate is not a speed win on this grid —
its value is bounded memory.

**C6 — Fig. 4 panel (e), 80 setups, corrected baseline 147.62 s**

| Run | Wall-clock | Coverage | Agreement |
|---|---|---|---|
| Corrected baseline (sequential) | 147.62 s | 80 / 80 | — (reference) |
| Exact parallel (8 jobs) | 43.95 s (3.36×) | 80 / 80 | 100.0% |
| Bitstate 256 MB (8 jobs) | 40.73 s | 80 / 80 | 100.0% |
| Adaptive (8 jobs) | 18.78 s (7.86×) | 34 measured / 46 inferred | 100.0% measured |

Adaptive miss rate: 0 / 46 inferred cells disagree with the corrected
baseline.

**C6 baseline note.** The C6 baseline above is a *corrected* baseline. The
authors' Nov 5, 2023 commit replaced working `str(value)` with
`convert_event_para_name_to_index` in `kivi/model_generator.py`, which returns
nothing for the `maintenance` event's `p` parameter, so model generation for
clean checkouts crashes; the pre-fix baseline (143.66 s, all 80 cells
violating) was generated with maintenance never running. The fix is
`return str(value)` for any parameter other than `targetDeployment`. With it,
the regenerated baseline matches the paper's panel (e) rule exactly
(non-violation iff P ≤ N−1; 15 clean cells).

## Paper and Documentation
Please find more documents in `documents/`, including an [overview of the system architecture](documents/sys_arch.md). We are still working on adding more docs onto this repo.

If you want to understand more details, please refer to our paper [Kivi: Verification for Cluster Management](https://arxiv.org/abs/2311.02800) and our [KubeCon presentation](https://static.sched.com/hosted_files/kccncna2023/9b/Kivi-KubeCon.pdf). 

## Contributors
This repo is part of the research project **Kivi: Verification for Cluster Management**, authored by [Bingzhe Liu](https://bingzhe.web.engr.illinois.edu/), [Gangmuk Lim](https://gangmuk.github.io/), [Ryan Beckett](https://www.microsoft.com/en-us/research/people/rybecket/) and [P. Brighten Godfrey](https://pbg.cs.illinois.edu/).

## Contact
Bingzhe Liu (bzheliu at gmail.com)

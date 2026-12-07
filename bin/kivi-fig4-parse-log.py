"""kivi-fig4-parse-log.py — parse a Kivi full-grid (-a) runner log into the
(N, P) or (N1, N2, P) verdict CSV that the Fig. 4 KNIME Python View scripts
expect.

Usage:
    python3 kivi-fig4-parse-log.py c6.log fig4-c6-verdicts.csv
    python3 kivi-fig4-parse-log.py c8_0_zhi7.log fig4-c8-verdicts.csv

Rule: every "Working on setup: {...}" line opens a cell. "Failure found at
scale ..." in the same block means violation. A cell is non-violation if
the next setup line (or the "N failure(s) are found!" summary line) arrives
with no failure line in between — the runner prints no explicit clean line
in the sweep path (verifier_logging is ERROR, and "No failure is found!"
only appears in the -o path). An explicit "No failure is found!" line, if
present, is also accepted.

Setup lines come in two forms:
  single node type (C6): {node type 0: N, deployment type 0: P}
  two node types (C8):   {node type 0: N1, node type 1: N2, deployment type 0: P}
The output columns follow the form found: N,P,verdict or N1,N2,P,verdict.
"""

import csv
import re
import sys

SETUP_1 = re.compile(
    r"Working on setup: \{node type 0: (\d+), deployment type 0: (\d+)\}")
SETUP_2 = re.compile(
    r"Working on setup: \{node type 0: (\d+), node type 1: (\d+), "
    r"deployment type 0: (\d+)\}")


def parse(log_path):
    rows = []
    cur = None
    two_types = None
    with open(log_path) as f:
        for ln in f:
            m2 = SETUP_2.match(ln)
            m1 = SETUP_1.match(ln) if not m2 else None
            if m2 or m1:
                # the previous setup had no failure line: it is clean
                if cur is not None:
                    rows.append((*cur, "non-violation"))
                if m2:
                    cur = (int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
                    two_types = True
                else:
                    cur = (int(m1.group(1)), int(m1.group(2)))
                    two_types = False
            elif ln.startswith("Failure found at scale") and cur is not None:
                rows.append((*cur, "violation"))
                cur = None
            elif ln.startswith("No failure is found") and cur is not None:
                rows.append((*cur, "non-violation"))
                cur = None
            elif "failure(s) are found" in ln and cur is not None:
                rows.append((*cur, "non-violation"))
                cur = None
    if cur is not None:
        rows.append((*cur, "non-violation"))
    return sorted(rows), two_types


if __name__ == "__main__":
    log_path, out_path = sys.argv[1], sys.argv[2]
    rows, two_types = parse(log_path)
    with open(out_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["N1", "N2", "P", "verdict"] if two_types
                   else ["N", "P", "verdict"])
        w.writerows(rows)
    n_v = sum(1 for r in rows if r[-1] == "violation")
    print(f"{len(rows)} setups: {n_v} violation, "
          f"{len(rows) - n_v} non-violation -> {out_path}")

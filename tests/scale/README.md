# ESAM at scale

The synthetic baseline in `data/` has 43 graph entries. A real programme has thousands. These two scripts
make a baseline the size of a real one, so the Cockpit (and anything else) can be measured against it.
Everything they write is invented; no real document is needed or used.

```bash
python tests/scale/make_scale_baseline.py /tmp/scale                  # 12 systems, 60 subsystems
python tests/scale/load_scale.py /tmp/scale --env esam_scale          # writes /tmp/scale/env.sh
# a database of its own, in psql on your ESAM Postgres (port 5433):
#   create database esam_scale;  \c esam_scale  create extension vector;
. /tmp/scale/env.sh                                                    # ESAM now points at the scale data
python tests/scale/load_scale.py /tmp/scale                           # graph + search store (zero vectors)
python -m crew.main cockpit                                            # or: esam cockpit
```

`--systems 36` makes one three times the size. Open a new shell (or unset the four `ESAM_` variables)
to point ESAM back at your own data.

| | systems | subsystems | documents | requirements | test cases | graph entries | links | chunks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1x (default) | 12 | 60 | 252 | 7,680 | 4,800 | 12,807 | 31,814 | 7,488 |
| 3x (`--systems 36`) | 36 | 180 | 756 | 23,040 | 14,400 | 38,415 | 95,438 | 22,464 |

## Cockpit, December 2026

Measured in the workspace (2 cores, Postgres 16 on the same machine, headless Chromium, 1400×900), each
the best of a few runs. Over a real network the sizes matter more than the times shown here.

Where the server's time goes, building `/api/cockpit` once:

| | 1x | 3x |
|---|---:|---:|
| graph snapshot | 195 ms | 676 ms |
| health report | 358 ms | 1,421 ms |
| Tasks tab part | 78 ms | 233 ms |
| ontology part | 77 ms | 242 ms |
| everything (`collect`) | 863 ms | 2,999 ms |
| `/api/version` (every 4 s per open page) | 18 ms | 45 ms |

What changed (`perf/cockpit-at-scale`):

1. **The Network view** (`simulate()` in `cockpit/static/index.html`) compared every pair of nodes 500
   times. A node is now pushed only by the nodes within 240 px of it, found through a grid. The small
   baseline's layout looks the same.
2. **Compressed responses.** `/api/cockpit` is the whole graph as JSON. It is now sent gzip-compressed
   (level 5: 15–25 ms for 8 MB, nearly as small as level 9 at a quarter of the time).
3. **The payload is built once per change.** `/api/cockpit` keeps the last payload until `/api/version`'s
   `data` fingerprint changes, so a refresh, a second open page or a second SE costs no rebuild. The runs
   and the Tasks tab's part are still built every time (a running task changes them without changing
   a fingerprint).

| | 1x before | 1x after | 3x before | 3x after |
|---|---:|---:|---:|---:|
| `/api/cockpit` sent | 7.8 MB | 0.38 MB | 23.5 MB | 1.10 MB |
| `/api/cockpit`, nothing changed | 0.87 s | 0.14 s | 2.72 s | 0.37 s |
| first load (page drawn) | 1.32 s | 0.67 s | 3.95 s | 1.48 s |
| Network view (page frozen) | 1.01 s | 0.37 s | 7.94 s | 0.93 s |
| Refresh button | 0.87 s | 0.55 s | 2.83 s | 1.05 s |
| switching tabs | ≤ 0.13 s | ≤ 0.12 s | ≤ 0.23 s | ≤ 0.24 s |

The first `/api/cockpit` after a change still takes the full build (0.9 s and 2.9 s): the health report
and the snapshot are the place to look next.

**Not changed, for a decision:** the Dashboard lists every finding. At 1x it is 38,000 px tall with
8,100 elements (720 requirements with no parent, each listed); at 3x 110,000 px and 23,600. It draws
quickly enough, but nobody reads a list that long. Capping each list (the first 20, then "show all N")
or grouping it by document is a design choice for the Dashboard's owner.

To measure again: start the Cockpit against the scale data and time it in a browser's developer tools
(Network tab for `/api/cockpit`; Performance tab for the Network view's long task).

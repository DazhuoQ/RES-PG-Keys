# RES-PG-Keys

Code and results of the paper **Query Resilience under Property Graph Keys**
(Dazhuo Qiu and Angela Bonifati). The full version, with appendices, is at
<https://github.com/DazhuoQ/res-pg-keys-full>.

Given a property graph that satisfies a set of PG-Keys and a target query,
the problem asks for the fewest operations (deleting a vertex, edge, label, or
property, or relabeling an edge or a vertex label) after which the target has
no answer, every key still holds, and every key still constrains the same
objects. `respg/` implements the exact algorithm **GF** (Group Flow,
Algorithm 1) and the compared methods; the other folders build the datasets,
run the experiments of Section 5, and draw its figures and tables.

## Layout

```
respg/          the algorithm and the compared methods
  instance.py   compiled instances (keys, scopes, and witnesses as supports of edges)
  loader.py     instances from the compiled pickles
  cone.py       the target cone (Lemma 4.1)
  gf.py         GF: Python side of the native core
  native/       GF's core in C++ (gfcore.cpp) and its Makefile
  ilp.py        the complete integer program, solved by HiGHS, SCIP, or CP-SAT
  methods.py    every method of Section 5 behind run(method, instance, limit)
  validate.py   independent check of a returned intervention
  run.py        one run in a fresh process
datasets/       from the public Neo4j releases to compiled instances
experiments/    the settings, jobs, and target selection of Q1-Q5
analysis/       Figures 4-8 and Table 3 from the collected results
results/        the collected results of the paper's runs
tests/          GF against the complete integer program
```

## Requirements

- Linux (the job runner pins runs to CPUs with `taskset`), `g++` with C++17
  (the paper used g++ 13.3 on Ubuntu 24.04).
- Python 3.11 and `pip install -r requirements.txt`. The paper used HiGHS 1.15
  (highspy 1.15.1), SCIP 10 (PySCIPOpt 6.3.0), and OR-Tools 9.15.
- To build the datasets: Neo4j 5.26 Community (`neo4j-community-5.26.0-unix.tar.gz`)
  and about 30 GB of disk for the compiled settings.

Build the native core and run the tests:

```bash
make -C respg/native
python -m tests.test_gf
```

The test compares GF and each ablation variant with the complete integer program
on the running example (optimum 6, Example 4) and on random instances.

## Figures and tables from the included results

`results/` holds every run behind Section 5: one compact row per run (dataset,
target, method, status, time, cost, validity, operations by type), the selected
targets, and the sizes of graph, target, and cone per instance.

```bash
python -m analysis.figures results figures            # Figures 4-8 (PDF) and their values
python -m analysis.ablation_table results/q4_runs.json.gz   # Table 3
python -m experiments.q5_case_study summary results/q5_runs.json.gz   # counts of Section 5.6
```

| File | Content |
|---|---|
| `q1_runs.json.gz` | Q1: GF, RES, RES-Repair, HiGHS on the simple cone, 6 key coverages, 5 datasets |
| `q2_runs.json.gz`, `q2_selection.json`, `q2_structure.json` | Q2: Figures 6 and 7, their targets, and the witness share and key amplification of each instance |
| `q3_runs.json.gz`, `q3_scale.json` | Q3: nested subsets, their targets and graph sizes |
| `q4_runs.json.gz` | Q4: the ablation variants |
| `q5_runs.json.gz` | Q5: the ICIJ case study |

## Reproducing the experiments

All commands run from the repository root; `DATA` is a directory for the
compiled instances and `NEO4J_DIR` (default `./neo4j`) holds the Neo4j copies.

**1. Download the datasets** into one directory:

| Dataset | File | Source |
|---|---|---|
| WWC 2019 | `wwc2019-50.dump` | [neo4j-graph-examples/wwc2019](https://github.com/neo4j-graph-examples/wwc2019) |
| Stack Overflow | `stackoverflow-50.dump` | [neo4j-graph-examples/stackoverflow](https://github.com/neo4j-graph-examples/stackoverflow) |
| FinCEN Files | `fincen-50.dump` | [neo4j-graph-examples/fincen](https://github.com/neo4j-graph-examples/fincen) |
| ICIJ Offshore Leaks | `icij.dump` | the Neo4j dump of the Offshore Leaks database ([ICIJ](https://github.com/ICIJ/offshoreleaks-data-packages)) |
| ILPG | `ILPG.cypher` | the Cypher export of the Italian legislation graph ([Zenodo](https://doi.org/10.5281/zenodo.11210265)) |

The files of the paper's runs, to check that a download is the same version:

```
315820     67879a7bca5c27b786ce40a29481419f0e0522787265e24199d47d92fcec2dee  wwc2019-50.dump
1831619    bb584dca57b6299a24799ae4fce64465fa1f49e7525578804c778f8b24a73c05  stackoverflow-50.dump
1407783    e0e8f0a5616ef50fa9407a1ee02138f027df6e4a1c2c6d3585e25e88119016b8  fincen-50.dump
364540369  527291aea3c88c7cb4a9071ea9fa092d08e7a40177d1c6fde396e16ec259baa5  icij.dump
431585578  1cdf6e8d35a0b3775bdab7749b8ab846c910a7eddff7e13f06153b75c5c51473  ILPG.cypher
```

**2. Create the Neo4j copies, the editable edges, and the compiled workloads:**

```bash
datasets/neo4j.sh setup neo4j-community-5.26.0-unix.tar.gz DOWNLOADS
datasets/neo4j.sh start
python -m datasets.add_edges                  # editable edges and alternatives
python -m datasets.discover_keys keys.json    # key discovery (Section 5.1); the workloads fix the keys found
for w in wwc_squad so_acc fincen_ben icij_dir ilpg_art ilpg_art_y; do python -m datasets.compile DATA $w; done
python -m datasets.ilpg_sweep DATA            # ILPG with the article-number rule on 0..all legislatures
python -m datasets.stats                      # Table 2
```

**3. Run each question.** A job file lists (dataset, target, method, limit);
`experiments.run_jobs` runs it in parallel, one fresh process per run, and
`experiments.collect` gathers the results. Each question writes to its own
results directory.

```bash
run() { python -m experiments.run_jobs DATA $1.jobs runs/$1 --cpus 0-43 && python -m experiments.collect runs/$1 results/$1_runs.json.gz; }

python -m experiments.q1_effectiveness build DATA
python -m experiments.q1_effectiveness jobs DATA q1.jobs && run q1

python -m experiments.q2_efficiency build DATA
python -m experiments.q2_efficiency gf-jobs DATA q2gf.jobs
python -m experiments.run_jobs DATA q2gf.jobs runs/q2 && python -m experiments.collect runs/q2 results/q2_runs.json.gz
python -m experiments.q2_efficiency select results/q2_runs.json.gz DATA results/q2_selection.json
python -m experiments.q2_efficiency build-local DATA results/q2_selection.json
python -m experiments.q2_efficiency structure DATA results/q2_selection.json results/q2_structure.json
python -m experiments.q2_efficiency jobs DATA results/q2_selection.json q2.jobs && run q2

python -m experiments.q3_scalability build results/q2_runs.json.gz DATA results/q3_scale.json
python -m experiments.q3_scalability jobs DATA results/q3_scale.json q3.jobs && run q3

python -m experiments.q4_ablation DATA q4.jobs && run q4

python -m experiments.q5_case_study build DATA
python -m experiments.q5_case_study jobs DATA q5.jobs && run q5
python -m experiments.q5_case_study detail DATA 12    # GF's and RES's operations on one target
```

The paper's runs used a 48-core AMD EPYC 9224 with 512 GB of RAM, CPUs 0-43,
one CPU per run and eight per CP-SAT run. Times depend on the machine; costs
and statuses do not.

## Methods

| Name in `respg/methods.py` | In the paper |
|---|---|
| `GF` | GF (Algorithm 1) |
| `GF-base`, `GF+cone`, ..., `GF+decomposition` | the rows of Table 3 |
| `HiGHS`, `SCIP`, `CP-SAT` | the solvers on the complete integer program |
| `RES`, `RES-Repair` | resilience ignoring the keys, and with a repair |
| `HiGHS-simple-cone` | HiGHS restricted to the simple cone |
| `HiGHS-deletions-only` | the optimum with deletions only (Section 5.6) |

All results in `results/` come from the native core in this repository,
except Table 3, which was measured with an earlier build of it. The two
differ only in how branching prices a group (Section 4.4), and every run of
Table 3 returns the same optimum as the complete integer program.

## License

The code is under the MIT License (LICENSE). The datasets are not included;
they keep the licenses of their sources.

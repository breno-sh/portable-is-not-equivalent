# Accepting the Target of a Cross-Cloud Migration: artefact

Data and scripts behind *Accepting the Target of a Cross-Cloud Migration: A
Non-Inferiority Test on Throughput and Cost per Unit of Work* (B. Vasconcelos
and C. Ferraz, Centro de Informática, UFPE; submitted to AINA 2027).

Everything runs offline with the Python 3 standard library (figures need
matplotlib):

```sh
./run_all.sh
```

The JSON files committed in `analysis/` and `results/` are the ones the paper
was written from. Bootstrap seeds are fixed, so a fresh run reproduces them.

## Data

| Path | What it is |
|---|---|
| `data/runs.jsonl` | July 2026 campaign: 940 runs on 17 two-vCPU types (AWS, Azure, GCP); the analysis leaves out the two burstable types (AWS `t3`, GCP `e2`) and uses 811 runs over 15 types. |
| `data/runs_nov.jsonl` | November 2026: 420 runs on AWS us-east-1 with the July AMI (July types again plus eight newer types). |
| `exp_nov/http_ext.jsonl` | HTTP benchmark with the client on a separate machine (four clients, keep-alive on and off). |
| `data/experiment_config.json` | Catalogue (family, architecture, vCPU, RAM) and on-demand Linux prices frozen on 2026-07-23. |
| `data/prices_verified.json` | How each price was obtained and on what date. |
| `exp_nov/` | Scripts that produced the November data. They launch EC2 instances and cost money. |
| `exp_dez/*.jsonl` | December 2026 HTTP runs with ApacheBench on a separate client: GCP n2 sources and the size rule's wrong choices (`http_ext_multi*.jsonl`, `http_ext_n2lento*.jsonl`), AWS Intel sources (`http_ext_aws_intel_0612.jsonl`) and Azure `D2s_v5` with and without a proximity placement group (`http_ext_d2s_ppg_0612.jsonl`, `http_ext_d2s_0612.jsonl`). One line per server: processor and boot clock (`cpu_info.mhz`), co-located and off-machine rates. |
| `exp_dez/raw_*/` | Raw per-server ApacheBench output behind each line. |
| `exp_dez/slow_probe.json`, `exp_dez/smt_probe.json` | Single-thread probes of the two GCP n2 host classes. |
| `exp_dez/logs/` | Campaign and screening logs: every n2 boot, its boot clock and host class (the "5 of 40" and "1 in 108" counts in §5.4). Local paths and account identifiers removed. |
| `exp_dez/*.py` | Scripts that produced the December data. They create VMs on GCP, AWS and Azure and cost money; project, account and subscription come from the command line. |

## Where each number in the paper comes from

| Paper | Script → output |
|---|---|
| §5.1, Fig. 1: cost per unit of work for the 60 candidate pairs; 41 to 47 change by more than 10%; equal-memory ranges | `cross.py`, `fig_scatter.py`, `costwork.py` → `analysis/cross.json`, `scatter.json`, `costwork_typelevel.json` |
| §5.2: 14 of 30 migrations with no accepted target; 7 wrong choices of the size rule and their HTTP ratios | `verdicts.py`, `decompose.py`, `wrong_list.py` → `verdicts.json`, `decompose.json`, `wrong_list.json` |
| §5.2: rejections also at α/6; no target even across instruction sets | `verdicts2.py`, `choose_target.py` (`SEL_ANYISA=1`) → `verdicts2.json`, `choose_m1.1_anyisa.json` |
| §5.3: held-out comparison of size, like-for-like, median and test (half partition and n = 3, 5, 10) | `choose_target.py` → `choose_m1.1.json`, `choose_m1.1_cost.json`, `choose_m1.1_n{3,5,10}.json`, `verdicts_budget.json` |
| §5.3: margin sweep 5%, 15%, 20% | `choose_target.py` (`SEL_MARGIN`) → `choose_m1.05.json`, `choose_m1.15.json`, `choose_m1.2.json` |
| §5.3, Fig. 2: injected-loss simulation (median 16% vs test 0.3% at a 10% loss) | `inject.py`, `inject2.py` → `inject.json`, `inject2.json` |
| §5.3: median with a guard band calibrated at the margin | `inject3.py` → `inject3.json` |
| §5.4: November runs, July verdicts regraded, newer types, HTTP off the machine | `nov_analysis.py` → `nov_analysis.json` |
| §5.4, Table 3: December HTTP, GCP n2 sources in each host class, size-rule wrong choices, co-located and off-machine | `dez_http.py` → `dez_http*.json` (one per `exp_dez/*.jsonl`) |
| §5.4: the other wrong choices (AWS Intel and Azure `D2s_v5` sources) on the same machine and off it | `dez_http_naogcp.py dez` → `dez_http_naogcp_dez.json` |
| §5.4: host classes (≈695 vs ≈1160 CPU events/s; boot clock 2799.998 MHz vs 2800.2–2800.3 MHz; 5 of 40 and 1 in 108 slower-class boots) | `exp_dez/*.jsonl` (`cpu_info.mhz`), `exp_dez/slow_probe.json`, `exp_dez/logs/` |

`choose_target.py` takes its settings from the environment: `SEL_MODES`
(noninf, equiv, cost), `SEL_MARGIN`, `SEL_NSEL` (runs per type for the budget
partition), `SEL_R` (draws), `SEL_B` (bootstrap resamples), `SEL_ANYISA`.

## Definitions used by the scripts

* **Candidates** of a source type: types on another provider with the same vCPU
  count, at least the source memory, and the same instruction set.
* **Ratio** φ = target score / source score per workload, oriented so that
  higher is better.
* **Non-inferiority test**: one-sided, 90% percentile bootstrap interval of φ
  against the floor 1/(1+δ), δ = 10% by default; on cost, the ceiling is
  (p_target/p_source)/(1+δ). Workloads are combined as an intersection–union
  test. Each candidate ends accepted, rejected or inconclusive.
* **Cost per unit of work**: κ = (p_target/p_source)/φ.
* **Burstable types** (AWS `t3`, GCP `e2`) are left out of every analysis.
* **Bootstrap**: percentile, seed 20271210, each group of runs resampled
  independently. Resamples: 4,000 per verdict (`verdicts*.py`, `decompose.py`,
  `nov_analysis.py`, `dez_http*.py`, `fig_scatter.py`); 2,000 per interval in the
  held-out draws of `choose_target.py` (`SEL_B`, 1,000 in the budget and
  either-ISA runs, see `run_all.sh`); 1,000 in the simulations (`inject*.py`,
  `verdicts_budget.py`). The 10,000 below belongs to the earlier version.
* PostgreSQL OLTP and random-read I/O are disk-bound and are excluded from
  cross-provider statements.

## Earlier version (July 2026 analysis and claim audit)

An earlier version of this work measured performance variation behind
nominally equivalent types and audited claims in the literature. Its scripts
and outputs stay here unchanged and are regenerated by the first lines of
`run_all.sh`.

### Contents

| Path | What it is |
|---|---|
| `data/runs.jsonl` | 940 provisioned runs on 17 two-vCPU types (AWS, Azure, GCP), July 2026; the analysis leaves out the two burstable types (AWS `t3`, GCP `e2`) and uses the other 811 runs over 15 types. One line per run: provider, region, type, processor model and ISA flags as recorded on the machine, kernel, start time, and the score of each of eight workloads. |
| `data/experiment_config.json` | Instance catalogue (family, architecture, vCPU, RAM) and on-demand Linux prices frozen on 2026-07-23. |
| `data/prices_verified.json` | How each price was obtained (provider pricing APIs) and on what date. |
| `analysis/envelope.py` | Nominally equivalent sets, performance variation per set at L0 and L1, directed migration ratios under L1 and L2. |
| `analysis/ci.py` | Reproducibility baseline across regions, bootstrap intervals, intra-type heterogeneity, acceptance check. |
| `analysis/wmw.py` | Exact Wilcoxon–Mann–Whitney test between the two processor models of a mixed pool. |
| `analysis/fig_*.py` | Figures 1 and 2 (need matplotlib; not required for any number). |
| `audit/` | The claim audit: every record, every screening decision and full-text code, the rubrics, the agent prompts, and `audit_numbers.py`. |

The runs come from the campaign of the companion study *Same Label, Different
Cost: Measured Cross-Cloud Instance Equivalence with MetricBox* (under review);
this paper adds no runs.

### Where each number in the paper comes from

| Paper | Output |
|---|---|
| Table 1 (variation per set, L0 → L1) | `results/envelope_strat.json` → `per_set` |
| Reproducibility baseline: 72 comparisons, median 1.003, p90 1.011, max 1.020 | `results/ci.json` → `noise_floor_dedicated` |
| Fig. 2, the 8 L2 pairs, 6–10 of 16 outside the margin, worst 58–76% | `results/ci.json` → `L2_pairs`, `worst_moves`; `results/envelope_strat.json` → `delivered_vs_source_L2` |
| Table 2 (intra-type heterogeneity on `Standard_D2s_v5`) | `results/ci.json` → `floor` |
| Table 2, column *p* (exact Wilcoxon–Mann–Whitney) | `results/wmw.json` |
| Acceptance check: 50 equivalent, 40 not, 6 inconclusive | `results/ci.json` → `acceptance_check` |
| §4, §6, §7 audit numbers (1921 → 1311 → 337 → 230 → 154 → 144; 11 = 7.6%; κ; unread by publisher) | `audit/audit_numbers.json` |

### Definitions used by the scripts

* **Nominally equivalent types**: same nominal vCPU and RAM in the measured catalogue.
* **Matching levels**: L0 nominal size; L1 + same instruction set; L2 = L1 + same
  silicon vendor (Intel, AMD, AWS Graviton3, Ampere Altra), read from the
  processor recorded on every run.
* **Burstable types** (AWS `t3`, GCP `e2`) are left out of every analysis: their
  CPU credits make throughput depend on prior load. Their runs stay in the data.
* **Equivalence margin**: log-symmetric, a migration is outside when
  φ < 1/1.1 or φ > 1.1.
* **Bootstrap**: percentile, 10,000 resamples, seed 20271210, each group of runs
  resampled independently. Medians pool all runs of a type across its regions.
* PostgreSQL OLTP and random-read I/O are disk-bound and are excluded from
  cross-provider statements.

### The claim audit and the use of LLM agents

Screening (1,311 records, title/abstract/keywords) and full-text coding (154 + 32
duplicated records) were done by **LLM agents (Claude Sonnet 5.5)**, one batch
per agent, following the written rubrics in `audit/rubrics/` (the agents
received the Portuguese originals; English translations sit beside them). The
prompt templates are in `audit/prompts/`. Each full-text code cites a short
verbatim quote with its page; a script found all 194 quotes in the PDFs (two
codes cite none). The κ values in the paper measure agreement between two
independent agent runs on the same 32 records, not agreement between people.

Files in `audit/`:

* `works.jsonl` — the 1,921 OpenAlex works (id, DOI, year, title, venue, type,
  which sources found it, whether the pre-filter kept it). Abstracts are not
  redistributed; fetch them from OpenAlex by id.
* `prefilter_terms.json` — the pre-filter terms.
* `screening.jsonl` — one decision per screened record.
* `fulltext_codes.jsonl` — every full-text code; `run` = 2 marks the duplicated
  subsample (`double_coded.json`). `margin` is `no`, `near` (approaches a band
  without stating it) or `threshold_no_value`.
* `predatory_venues.json` — the venues and DOI prefixes excluded as predatory or
  hijacked, with the list each comes from (consulted 27 November 2026).
* `audit_numbers.py` — regenerates every audit number.

Source labels: `research_line` is the output of the most prolific research line
in cloud portability, `research_line_collaborators` the other works of its
fifteen core collaborators, `keyword_sweep` the twelve keyword queries (2024
onwards), `second_author_cluster` the fourth source.

The PDFs read in the audit are not redistributed (copyright).

## Licence

Code: MIT. Data and audit records: CC BY 4.0. See `LICENSE`.


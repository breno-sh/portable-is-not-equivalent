# One Declaration, Many Machines — artefact

Data and scripts behind the paper *One Declaration, Many Machines: Measuring
Performance Variation Behind Multi-Cloud Portability* (B. Vasconcelos and
C. Ferraz, Centro de Informática, UFPE; submitted to AINA 2027).

Everything runs offline with the Python 3 standard library:

```sh
./run_all.sh
```

It rewrites `results/` and `audit/audit_numbers.json`. The JSON files committed
in `results/` are the ones the paper was written from; a fresh run reproduces
them byte for byte (the bootstrap seed is fixed).

## Contents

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

## Where each number in the paper comes from

| Paper | Output |
|---|---|
| Table 1 (variation per set, L0 → L1) | `results/envelope_strat.json` → `per_set` |
| Reproducibility baseline: 72 comparisons, median 1.003, p90 1.011, max 1.020 | `results/ci.json` → `noise_floor_dedicated` |
| Fig. 2, the 8 L2 pairs, 6–10 of 16 outside the margin, worst 58–76% | `results/ci.json` → `L2_pairs`, `worst_moves`; `results/envelope_strat.json` → `delivered_vs_source_L2` |
| Table 2 (intra-type heterogeneity on `Standard_D2s_v5`) | `results/ci.json` → `floor` |
| Table 2, column *p* (exact Wilcoxon–Mann–Whitney) | `results/wmw.json` |
| Acceptance check: 50 equivalent, 40 not, 6 inconclusive | `results/ci.json` → `acceptance_check` |
| §4, §6, §7 audit numbers (1921 → 1311 → 337 → 230 → 154 → 144; 11 = 7.6%; κ; unread by publisher) | `audit/audit_numbers.json` |

## Definitions used by the scripts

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

## The claim audit and the use of LLM agents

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

## Version for "Accepting the Target of a Cross-Cloud Migration" (AINA 2027, v3)

The paper was reframed around an acceptance test for a migration target, on a
throughput floor or a cost ceiling (US$ per unit of work). New scripts, all
standard-library Python except the two figure scripts:

- `analysis/choose_target.py` — held-out comparison of selection rules (size,
  like-for-like, point estimate, test); env `SEL_MODES` (noninf, equiv, cost),
  `SEL_MARGIN`, `SEL_NSEL` (budget partition), `SEL_R`, `SEL_B`.
- `analysis/verdicts.py`, `analysis/decompose.py` — accepted/rejected/inconclusive
  per candidate; size-rule failures split into wrong choice vs no target.
- `analysis/inject.py` — injected-loss simulation (operating curve, Fig. 2).
- `analysis/cross.py`, `analysis/fig_scatter.py` — cost per unit of work for
  every pair of machines; central scatter (Fig. 1).
- `analysis/nov_analysis.py` — November 2026 runs: stability against July,
  July verdicts regraded, newer types, HTTP with the client off the machine.

November data: `data/runs_nov.jsonl` (420 runs, AWS us-east-1, July AMI) and
`exp_nov/http_ext.jsonl` (50 servers). The scripts that produced them are in
`exp_nov/` (they launch EC2 instances and cost money).

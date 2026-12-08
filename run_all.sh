#!/bin/sh
# Regenerates every number in the paper. Python 3.9+, standard library only.
set -e
cd "$(dirname "$0")"
python3 analysis/envelope.py data/runs.jsonl data/experiment_config.json > results/envelope.log
python3 analysis/ci.py data/runs.jsonl data/experiment_config.json > results/ci.log
python3 analysis/wmw.py data/runs.jsonl > results/wmw.log
python3 audit/audit_numbers.py > results/audit.log
echo "done: results/*.json, results/*.log, audit/audit_numbers.json"
# Figures (optional, need matplotlib):
#   python3 analysis/fig_moves.py      results/fig_moves.pdf
#   python3 analysis/fig_concept.py flat results/fig_concept.pdf

# --- AINA 2027 v3 (cost per unit of work, acceptance test, November runs) ---
python3 analysis/choose_target.py data/runs.jsonl data/experiment_config.json > results/choose_m1.1.log
SEL_MODES=cost SEL_TAG=cost python3 analysis/choose_target.py data/runs.jsonl data/experiment_config.json > results/choose_m1.1_cost.log
SEL_ANYISA=1 SEL_MODES=noninf SEL_R=10 SEL_B=1000 python3 analysis/choose_target.py data/runs.jsonl data/experiment_config.json > results/choose_m1.1_anyisa.log
for n in 3 5 10; do SEL_NSEL=$n SEL_MODES=noninf SEL_B=1000 python3 analysis/choose_target.py data/runs.jsonl data/experiment_config.json > results/choose_n$n.log; done
for m in 1.05 1.15 1.2; do SEL_MARGIN=$m SEL_MODES=noninf SEL_R=20 SEL_B=2000 python3 analysis/choose_target.py data/runs.jsonl data/experiment_config.json > results/choose_m$m.log; done
python3 analysis/verdicts.py data/runs.jsonl data/experiment_config.json > results/verdicts.log
python3 analysis/decompose.py data/runs.jsonl data/experiment_config.json > results/decompose.log
python3 analysis/inject.py data/runs.jsonl data/experiment_config.json > results/inject.log
python3 analysis/cross.py data/runs.jsonl data/experiment_config.json > results/cross.log
python3 analysis/nov_analysis.py > results/nov_analysis.log
# Figures (matplotlib): python3 analysis/fig_scatter.py results/fig_scatter.pdf; python3 analysis/fig_operating.py results/fig_operating.pdf
# New cloud runs (cost money, AWS account and key needed): exp_nov/run_campaign.sh, exp_nov/run_topup.sh, exp_nov/http_ext.py
python3 analysis/inject2.py data/runs.jsonl data/experiment_config.json > results/inject2.log
python3 analysis/verdicts_budget.py data/runs.jsonl data/experiment_config.json > results/verdicts_budget.log
python3 analysis/wrong_list.py > results/wrong_list.log
python3 analysis/inject3.py data/runs.jsonl data/experiment_config.json > results/inject3.log
python3 analysis/verdicts2.py data/runs.jsonl data/experiment_config.json > results/verdicts2.log
python3 analysis/costwork.py data/runs.jsonl data/experiment_config.json > results/costwork.log
# --- December 2026: HTTP with the client off the machine ---
for f in http_ext_multi http_ext_multi_n2lento http_ext_multi_n2rapido; do python3 analysis/dez_http.py exp_dez/$f.jsonl analysis/dez_http_$f.json > results/dez_http_$f.log; done
python3 analysis/dez_http.py exp_dez/http_ext_n2lento_comb.jsonl analysis/dez_http_n2lento_comb.json > results/dez_http_n2lento_comb.log
python3 analysis/dez_http.py > results/dez_http.log
python3 analysis/dez_http_naogcp.py dez > results/dez_http_naogcp_dez.log
python3 analysis/dez_http_naogcp.py nov > results/dez_http_naogcp_nov.log
# New cloud runs (cost money): exp_dez/http_ext_multi.py --help

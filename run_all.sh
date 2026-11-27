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

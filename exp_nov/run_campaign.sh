#!/bin/bash
# AINA 2027 November campaign: 6 July AWS types x 15 runs + 8 newer types x 10 runs,
# us-east-1, same AMI as July (2026-07-21), one process per type, blast 5.
cd "$(dirname "$0")"
SG=sg-0002fcf39bcca5986
run() { t=$1; n=$2
  timeout 14400 python3 smart_experiment.py --key-name aina2027-exp --key-path ~/.ssh/aina2027-exp.pem \
    --region us-east-1 --security-group $SG --runs $n --instance-type $t --blast 5 \
    --results-dir $PWD/nov/$t > logs/$t.log 2>&1; echo "$t rc=$?" >> logs/_done.txt; }
mkdir -p nov logs; : > logs/_done.txt
for t in m6i.large m6a.large m7g.large c6i.large c6a.large c7g.large; do run $t 15 & sleep 3; done
for t in m7i.large m7a.large m8g.large c7i.large c7a.large c8g.large m8i.large m8a.large; do run $t 10 & sleep 3; done
wait
echo ALLDONE >> logs/_done.txt

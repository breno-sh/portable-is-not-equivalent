#!/bin/bash
# Top-up to n=30 per type: +15 for the July types, +20 for the newer types (separate dir nov2).
cd "$(dirname "$0")"
SG=sg-0002fcf39bcca5986
run() { t=$1; n=$2
  timeout 14400 python3 smart_experiment.py --key-name aina2027-exp --key-path ~/.ssh/aina2027-exp.pem \
    --region us-east-1 --security-group $SG --runs $n --instance-type $t --blast 5 \
    --results-dir $PWD/nov2/$t > logs/topup_$t.log 2>&1; echo "topup $t rc=$?" >> logs/_done.txt; }
mkdir -p nov2
for t in m6i.large m6a.large m7g.large c6i.large c6a.large c7g.large; do run $t 15 & sleep 3; done
for t in m7i.large m7a.large m8g.large c7i.large c7a.large c8g.large m8i.large m8a.large; do run $t 20 & sleep 3; done
wait
echo TOPUPDONE >> logs/_done.txt

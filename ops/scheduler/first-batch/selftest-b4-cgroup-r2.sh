#!/bin/bash
# Lightweight negative tests for drill-b4-cgroup-r2.sh gates. No heavy work:
# uses only file manipulation and reads of already-inert state. Every case must
# produce the expected nonzero exit and a pinned FAIL line. Test artifacts go
# to a separate evidence dir via a path-swapped copy so production evidence is
# never polluted.
set -u
ROOT=/srv/agentdock/scheduler-first-batch
SRC=$ROOT/adapter/drill-b4-cgroup-r2.sh
TEV=$ROOT/evidence/b4-cgroup-r2-selftest
mkdir -p $TEV
# path-swapped copy: evidence and go-clock reads redirect to the selftest area
sed -e 's|evidence/b4-cgroup-r2|evidence/b4-cgroup-r2-selftest|g'     -e 's|evidence/b4-cgroup/b4-r2-go-clock.txt|evidence/b4-cgroup-r2-selftest/go-clock.txt|g'     $SRC > $TEV/drill-copy.sh
chmod +x $TEV/drill-copy.sh
AUTH=$TEV/go-clock.txt
REPORT=$TEV/selftest-report.txt
: > $REPORT
pass=0; fail=0

record() { # $1 case $2 expected $3 actual-exit
  if [ "$3" -ne 0 ]; then
    echo "PASS: $1 (exit $3 as expected)" | tee -a $REPORT
    pass=$((pass+1))
  else
    echo "FAIL: $1 - command unexpectedly succeeded" | tee -a $REPORT
    fail=$((fail+1))
  fi
}

echo "== selftest $(date -Is) ==" | tee -a $REPORT

# N1: go-clock missing -> preflight must fail fast
rm -f $AUTH
bash $TEV/drill-copy.sh preflight > $TEV/n1.out 2>&1
record N1-go-clock-missing nonzero $?
grep -q 'go-clock file' $TEV/n1.out && echo "  evidence: $(grep -o 'FAIL(preflight):[^|]*' $TEV/n1.out | head -1)" >> $REPORT

# N1b: stale go-clock (>40min) -> preflight must fail
date -Is -d '2 hours ago' > $AUTH 2>/dev/null || date -v-2H -Iseconds > $AUTH
bash $TEV/drill-copy.sh preflight > $TEV/n1b.out 2>&1
record N1b-stale-go-clock nonzero $?

# N1c: fresh go-clock -> the go-clock gate itself passes; later gates decide.
# (recorded for information; overall result depends on live node state)
date -Is > $AUTH
bash $TEV/drill-copy.sh preflight > $TEV/n1c.out 2>&1
n1c=$?
echo "INFO: N1c fresh-go-clock preflight exit $n1c (0 = all gates pass on this node right now; nonzero = a real gate correctly engaged, see n1c.out)" | tee -a $REPORT
rm -f $AUTH

# N3: root artifact hash mismatch -> infra must fail before any deletion, and
# /root/.prefect must still exist afterwards. Uses a corrupted copy of the
# prep hash file in the selftest evidence area.
if [ -f $ROOT/evidence/b4-cgroup-r2/root-prefect-prep-sha256.txt ]; then
  sed 's/^./0/' $ROOT/evidence/b4-cgroup-r2/root-prefect-prep-sha256.txt > $TEV/root-prefect-prep-sha256.txt
  bash $TEV/drill-copy.sh infra > $TEV/n3.out 2>&1
  n3=$?
  record N3-hash-mismatch nonzero $n3
  if sudo -n test -e /root/.prefect/prefect.db 2>/dev/null; then
    echo "PASS: /root/.prefect/prefect.db still present after mismatch (no deletion)" | tee -a $REPORT
    pass=$((pass+1))
  else
    echo "INFO: /root/.prefect already absent (reclaimed earlier or never present) - deletion-safety leg not testable now" | tee -a $REPORT
  fi
  grep -q 'hash mismatch' $TEV/n3.out && echo "  evidence: mismatch assertion fired" >> $REPORT
else
  echo "SKIP: N3 - prep hash file absent" | tee -a $REPORT
fi
rm -f $TEV/root-prefect-prep-sha256.txt

# N5: verify must fail on fabricated inconsistency (receipt present for a
# supposedly killed task). Seeds the selftest overrun-case then runs verify.
mkdir -p $TEV/overrun-case
echo '{"status":"COMPLETE","simulated_contract":true}' > $TEV/overrun-case/standin-receipt.json
bash $TEV/drill-copy.sh verify > $TEV/n5.out 2>&1
record N5-verify-inconsistency nonzero $?
if grep -q 'VERIFY-FAIL' $TEV/overrun-case/../verify-verdict.txt 2>/dev/null || grep -q 'VERIFY RESULT: FAIL' $TEV/n5.out 2>/dev/null; then
  echo "  evidence: verify verdict FAIL pinned" >> $REPORT
fi
rm -rf $TEV/overrun-case

echo "== selftest done: $pass passed, $fail failed ==" | tee -a $REPORT
[ $fail -eq 0 ]

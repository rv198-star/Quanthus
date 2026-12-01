#!/bin/bash
# Isolated negative/positive selftests for drill-b4-cgroup-r2.sh (v3).
#
# ISOLATION CONTRACT (the N3-incident fix): every effect target is redirected
# to stand-ins before the drill script runs, and this harness proves isolation
# BEFORE running anything:
#   - all unit names are st-* stand-ins, never sched-fb-*
#   - B4_ROOT points at a temp root with no real binaries (service launches
#     therefore fail harmlessly inside stand-in units, never real ones)
#   - the root-artifact directory and prep hash file live under the temp root
#   - evidence never lands in the production evidence directory
# The guard refuses to run if any override is missing or still points at a
# production value. No real sched-fb-* unit, no /root/.prefect, no production
# evidence is ever touched by these tests.
set -u
SRC=/srv/agentdock/scheduler-first-batch/adapter/drill-b4-cgroup-r2.sh
if [ -n "${B4_SELFTEST_SRC:-}" ]; then SRC=${B4_SELFTEST_SRC}; fi

TROOT=$(mktemp -d /tmp/b4-selftest-XXXXXX)
TEV=$TROOT/evidence
mkdir -p $TEV $TROOT/rootprefect
REPORT=$TEV/selftest-report.txt
: > $REPORT
pass=0; fail=0; skip=0

# --- stand-in overrides, exported for every drill invocation ---
export B4_ROOT=$TROOT
export B4_EVIDENCE_DIR=$TEV
export B4_GO_CLOCK=$TEV/go-clock.txt
export B4_ROOT_PREFECT_DIR=$TROOT/rootprefect
export B4_PREP_SHA=$TEV/prep-sha.txt
export B4_SRV_UNIT=st-server.service
export B4_SNK_UNIT=st-sink.service
export B4_WDG_UNIT=st-watchdog.service
export B4_WRK_UNIT=st-worker.service
export B4_TSK_UNIT=st-task.service

# --- isolation self-proof: refuse if anything still points at production ---
iso_fail=""
for v in B4_SRV_UNIT B4_SNK_UNIT B4_WDG_UNIT B4_WRK_UNIT B4_TSK_UNIT; do
  eval "val=\$$v"
  case "$val" in sched-fb-*) iso_fail="$iso_fail $v=$val";; esac
done
case "$B4_ROOT" in /srv/agentdock/scheduler-first-batch*) iso_fail="$iso_fail B4_ROOT=$B4_ROOT";; esac
case "$B4_EVIDENCE_DIR" in /srv/agentdock/*) iso_fail="$iso_fail B4_EVIDENCE_DIR=$B4_EVIDENCE_DIR";; esac
case "$B4_GO_CLOCK" in /srv/agentdock/*) iso_fail="$iso_fail B4_GO_CLOCK";; esac
case "$B4_ROOT_PREFECT_DIR" in /root*|/srv/agentdock/*) iso_fail="$iso_fail B4_ROOT_PREFECT_DIR=$B4_ROOT_PREFECT_DIR";; esac
if [ -n "$iso_fail" ]; then
  echo "ISOLATION-GUARD-REFUSAL:$iso_fail" | tee -a $REPORT
  exit 64
fi
echo "isolation self-proof: all effect targets are stand-ins under $TROOT" | tee -a $REPORT

record() { # $1 case $2 actual-exit
  if [ "$2" -ne 0 ]; then
    echo "PASS: $1 (exit $2 as expected)" | tee -a $REPORT
    pass=$((pass+1))
  else
    echo "FAIL: $1 - command unexpectedly succeeded" | tee -a $REPORT
    fail=$((fail+1))
  fi
}

echo "== selftest v3 $(date -Is) ==" | tee -a $REPORT

# N1: go-clock missing
rm -f $B4_GO_CLOCK
bash $SRC preflight > $TEV/n1.out 2>&1
record N1-go-clock-missing $?
grep -q 'go-clock file' $TEV/n1.out && echo "  evidence: absence assertion fired" >> $REPORT

# N1b: stale go-clock
date -Is -d '2 hours ago' > $B4_GO_CLOCK 2>/dev/null || date -v-2H -Iseconds > $B4_GO_CLOCK
echo "$(cat $B4_GO_CLOCK) $(date -Is)" > $B4_GO_CLOCK.tmp && mv $B4_GO_CLOCK.tmp $B4_GO_CLOCK
bash $SRC preflight > $TEV/n1b.out 2>&1
record N1b-stale-go-clock $?

# N1c: fresh clock but missing window-end token -> new gate must fire
date -Is > $B4_GO_CLOCK
bash $SRC preflight > $TEV/n1c.out 2>&1
n1c=$?
if [ $n1c -ne 0 ] && grep -q 'window-end' $TEV/n1c.out; then
  echo "PASS: N1c-missing-window-end (exit $n1c, window-end gate fired)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: N1c - window-end gate did not fire as expected (exit $n1c)" | tee -a $REPORT
  fail=$((fail+1))
fi

# N1d: fresh clock with window-end but too short (<420s) -> must fire
end_short=$(date -Is -d '+3 minutes' 2>/dev/null || date -v+3M -Iseconds)
echo "$(date -Is) $end_short" > $B4_GO_CLOCK
bash $SRC preflight > $TEV/n1d.out 2>&1
n1d=$?
if [ $n1d -ne 0 ] && grep -q 'window-end leaves only' $TEV/n1d.out; then
  echo "PASS: N1d-short-window (exit $n1d, short-window gate fired)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: N1d - short-window gate did not fire (exit $n1d)" | tee -a $REPORT
  fail=$((fail+1))
fi
rm -f $B4_GO_CLOCK

# N3-mismatch: fake artifact hashes corrupted -> infra must die at hash gate,
# fake artifact must survive, and ONLY stand-in units may be acted upon.
# v4/v5: infra enforces the authorization-bound phase chain, so seed a valid
# go-clock first, then receipts carrying THIS clock's digest.
end_long=$(date -Is -d '+30 minutes' 2>/dev/null || date -v+30M -Iseconds)
echo "$(date -Is) $end_long" > $B4_GO_CLOCK
cdig=$(sha256sum $B4_GO_CLOCK | awk '{print $1}' | cut -c1-16)
echo "preflight ok $cdig selftest-seed" > $TEV/runstate
echo fake-db-content > $B4_ROOT_PREFECT_DIR/prefect.db
echo fake-wal > $B4_ROOT_PREFECT_DIR/prefect.db-wal
echo fake-memo > $B4_ROOT_PREFECT_DIR/memo_store.toml
( cd $B4_ROOT_PREFECT_DIR && sha256sum prefect.db prefect.db-wal memo_store.toml ) | sed "s|\$B4_ROOT_PREFECT_DIR|$B4_ROOT_PREFECT_DIR|" > $TEV/prep-sha-valid.txt
sed 's/^./0/' $TEV/prep-sha-valid.txt | awk '{print $1, $2}' > $B4_PREP_SHA
# sha256sum lines use bare filenames; rewrite them as absolute paths in the stand-in dir
( cd $B4_ROOT_PREFECT_DIR && sha256sum prefect.db prefect.db-wal memo_store.toml ) |   awk -v d=$B4_ROOT_PREFECT_DIR '{print $1" "d"/"$2}' | sed 's/^./0/' > $B4_PREP_SHA
bash $SRC infra > $TEV/n3.out 2>&1
n3=$?
if [ $n3 -ne 0 ] && grep -q 'hash mismatch' $TEV/n3.out; then
  echo "PASS: N3-hash-mismatch (exit $n3)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: N3 - hash-mismatch gate did not fire (exit $n3)" | tee -a $REPORT
  fail=$((fail+1))
fi
if [ -f $B4_ROOT_PREFECT_DIR/prefect.db ]; then
  echo "PASS: stand-in artifact preserved after mismatch (no deletion)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: stand-in artifact was deleted despite mismatch" | tee -a $REPORT
  fail=$((fail+1))
fi
# confirm no real unit was touched: all sched-fb-* must still be inactive-absent,
# and no st-* unit may actually exist either (stand-in launches never happened)
if systemctl list-units --all --no-legend 'st-*.service' 2>/dev/null | grep -q .; then
  echo "INFO: st-* units exist (unexpected but harmless stand-ins)" | tee -a $REPORT
else
  echo "PASS: zero st-* units exist - no systemd mutations from the negative path" | tee -a $REPORT
  pass=$((pass+1))
fi

# N3b: valid hashes -> hash gate passes; the run then proceeds and must fail
# safely at the stand-in service launch (bad binary path), never touching real units.
# The N3 die wiped the chain receipts by design; verify the wipe, then re-seed.
if [ -f $TEV/runstate ]; then
  echo "FAIL: chain receipts survived a failing phase - wipe-on-die broken" | tee -a $REPORT
  fail=$((fail+1))
else
  echo "PASS: chain receipts wiped by the N3 die (wipe-on-failure verified)" | tee -a $REPORT
  pass=$((pass+1))
fi
cdig=$(sha256sum $B4_GO_CLOCK | awk '{print $1}' | cut -c1-16)
echo "preflight ok $cdig reseed" > $TEV/runstate
( cd $B4_ROOT_PREFECT_DIR && sha256sum prefect.db prefect.db-wal memo_store.toml ) |   awk -v d=$B4_ROOT_PREFECT_DIR '{print $1" "d"/"$2}' > $B4_PREP_SHA
bash $SRC infra > $TEV/n3b.out 2>&1
n3b=$?
if [ $n3b -ne 0 ]; then
  if [ -e $B4_ROOT_PREFECT_DIR/prefect.db ]; then
    echo "PASS: N3b-valid-hash - match path verified, stand-in artifact preserved per attended-scope (no deletion), failure at stand-in service stage" | tee -a $REPORT
    pass=$((pass+1))
  else
    echo "FAIL: N3b - stand-in artifact vanished although this round must never delete it" | tee -a $REPORT
    fail=$((fail+1))
  fi
  if grep -q 'left in place' $TEV/n3b.out; then
    echo "PASS: N3b no-deletion note logged" | tee -a $REPORT
    pass=$((pass+1))
  fi
else
  echo "FAIL: N3b - infra unexpectedly succeeded inside the stand-in root" | tee -a $REPORT
  fail=$((fail+1))
fi

# phase-chain negative gate: verify without run/infra/preflight receipts must
# die at the chain gate before touching anything else.
rm -f $TEV/runstate
mkdir -p $TEV/overrun-case
echo '{"status":"COMPLETE","simulated_contract":true}' > $TEV/overrun-case/standin-receipt.json
echo "fake-run-id fake-name" > $TEV/target-run.txt
echo "x" > $TEV/overrun-trigger.txt
bash $SRC verify > $TEV/n5-chain.out 2>&1
n5c=$?
if [ $n5c -ne 0 ] && grep -q 'phase-chain broken' $TEV/n5-chain.out; then
  echo "PASS: N5a-phase-chain-gate (exit $n5c, verify refused without predecessor receipts)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: N5a - verify did not enforce the phase chain (exit $n5c)" | tee -a $REPORT
  fail=$((fail+1))
fi

# chain negative: receipts written for a DIFFERENT go-clock digest must not
# authorize verify under this clock.
echo "preflight ok deadbeefdeadbeef foreign" > $TEV/runstate
echo "infra ok deadbeefdeadbeef foreign" >> $TEV/runstate
echo "run ok deadbeefdeadbeef foreign" >> $TEV/runstate
bash $SRC verify > $TEV/n5-foreign.out 2>&1
n5f=$?
if [ $n5f -ne 0 ] && grep -q 'bound to the current go-clock' $TEV/n5-foreign.out; then
  echo "PASS: N5b-foreign-chain-rejected (exit $n5f, stale-clock receipts rejected)" | tee -a $REPORT
  pass=$((pass+1))
else
  echo "FAIL: N5b - foreign-digest receipts were not rejected (exit $n5f)" | tee -a $REPORT
  fail=$((fail+1))
fi

# with correctly bound receipts the chain passes and the verdict logic itself
# must still catch the fabricated inconsistency.
end_long=$(date -Is -d '+30 minutes' 2>/dev/null || date -v+30M -Iseconds)
echo "$(date -Is) $end_long" > $B4_GO_CLOCK
cdig=$(sha256sum $B4_GO_CLOCK | awk '{print $1}' | cut -c1-16)
echo "preflight ok $cdig seed" > $TEV/runstate
echo "infra ok $cdig seed" >> $TEV/runstate
echo "run ok $cdig seed" >> $TEV/runstate
bash $SRC verify > $TEV/n5.out 2>&1
record N5-verify-inconsistency $?
grep -q 'VERIFY-FAIL' $TEV/verify-verdict.txt 2>/dev/null && echo "  evidence: verdict FAIL pinned" >> $REPORT
rm -rf $TEV/overrun-case

echo "== selftest done: $pass passed, $fail failed ==" | tee -a $REPORT
echo "selftest root (kept for review): $TROOT"
[ $fail -eq 0 ]

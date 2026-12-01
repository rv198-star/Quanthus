#!/bin/bash
# B4-cgroup r2 drill driver, review revision 2 (round
# scheduler-prefect-first-batch-b4-cgroup-20261130-r2).
#
# Proves: worker and task in SEPARATE transient systemd services with
# MemoryMax/CPUQuota/KillMode=control-group; a controlled task memory overrun
# kills only the task side while sshd, the SSH control session, server, sink,
# watchdog and worker stay usable; business lock/receipt/platform state stay
# consistent; a crash-loss or consistency alert is delivered. Control plane is
# rebuilt as User=agentdock with WorkingDirectory + PREFECT_HOME/PREFECT_API_URL
# and /root/.prefect is hash-verified against the preserved capture before
# reclamation.
#
# Failure discipline: set -euo pipefail, every external effect is asserted,
# any failure pins evidence then runs a safe closeout of this drill's own
# transient units (never touching production) before exiting nonzero.
#
# Phases: preflight | infra | run | verify | teardown
# HARD GATES in preflight: go-clock file with a fresh ISO timestamp; never in
# 05:30-09:30 / 17:30-22:30 CST; no active non-infrastructure systemd scopes;
# no >1.5G RSS non-pilot process; MemAvailable >= 3 GiB; pilot db readable.
set -euo pipefail
# ROOT is overridable ONLY for isolated selftests (stand-in root without real
# binaries); production runs always use the default pilot root.
ROOT=${B4_ROOT:-/srv/agentdock/scheduler-first-batch}
export PREFECT_HOME=$ROOT/prefect-home
export PREFECT_API_URL=http://127.0.0.1:4200/api
# Utility probes (clock parsing, sqlite inspection, API checks) only use the
# standard library, so the system python3 is fine and keeps selftests runnable
# inside stand-in roots that have no venv. Fall back to the venv interpreter.
if command -v python3 >/dev/null 2>&1; then PY=$(command -v python3); else PY=$ROOT/env/bin/python; fi
P=$ROOT/env/bin/prefect
AD=$ROOT/adapter

# Effect targets are overridable ONLY so negative selftests can run entirely
# against isolated stand-ins. Production values are the defaults; the selftest
# harness is required to override every one of them and prove isolation.
SRV=${B4_SRV_UNIT:-sched-fb-server.service}
SNK=${B4_SNK_UNIT:-sched-fb-sink.service}
WDG=${B4_WDG_UNIT:-sched-fb-watchdog.service}
WRK=${B4_WRK_UNIT:-sched-fb-worker.service}
TSK=${B4_TSK_UNIT:-sched-fb-task.service}
EV=${B4_EVIDENCE_DIR:-$ROOT/evidence/b4-cgroup-r2}
AUTH_FILE=${B4_GO_CLOCK:-$ROOT/evidence/b4-cgroup/b4-r2-go-clock.txt}
ROOT_PREFECT_DIR=${B4_ROOT_PREFECT_DIR:-/root/.prefect}
PREP_SHA=${B4_PREP_SHA:-$EV/root-prefect-prep-sha256.txt}
mkdir -p $EV

phase=$1
RUNSTATE=$EV/runstate

log() { echo "$@" | tee -a $EV/$phase.log; }

clock_digest() {
  sha256sum "$AUTH_FILE" 2>/dev/null | awk '{print $1}' | cut -c1-16
}

write_receipt() {
  # bound to THIS go-clock content: a receipt proves its phase ran under this
  # exact release, never under an older one
  echo "$1 ok $(clock_digest) $(date -Is)" >> $RUNSTATE
}

need_receipt() {
  local cdig
  cdig=$(clock_digest)
  [ -z "$cdig" ] && die "cannot compute go-clock digest - effect phases need the release file"
  grep -q "^$1 ok $cdig " $RUNSTATE 2>/dev/null || die "phase-chain broken: no success receipt for $1 bound to the current go-clock - rerun the chain from preflight under this release"
}

clear_receipts() {
  # any chain failure invalidates the whole chain: later phases may never
  # resume on stale partial receipts
  rm -f $RUNSTATE 2>/dev/null || true
}

check_window() {
  [ -f "$AUTH_FILE" ] || die "go-clock file $AUTH_FILE absent - effect phases require the same release as preflight"
  wend=$($PY -c "
import sys
from datetime import datetime, timezone
try:
    toks = open('$AUTH_FILE').read().strip().split()
    start = datetime.fromisoformat(toks[0].replace('Z', '+00:00'))
    end = datetime.fromisoformat(toks[1].replace('Z', '+00:00'))
    now = datetime.now(timezone.utc)
    print(int((end.astimezone(timezone.utc) - now).total_seconds()), int((now - start.astimezone(timezone.utc)).total_seconds()))
except Exception:
    print('parse-error')
" 2>/dev/null)
  [ "$wend" = parse-error ] && die "go-clock unparseable in effect phase revalidation"
  rem=$(echo $wend | awk '{print $1}')
  age=$(echo $wend | awk '{print $2}')
  if [ "$age" -gt 2400 ] || [ "$age" -lt -120 ]; then
    die "go-clock no longer fresh (age $age seconds) - effect phases need the same released idle verification"
  fi
  if [ "$rem" -lt 240 ]; then
    die "window-end is only $rem seconds away - refusing to start or continue an effect phase this close to the window boundary"
  fi
  log "window revalidation ok: $rem seconds to window end"
}

closeout() {
  # Safe closeout of drill-owned units only; idempotent, best-effort, evidence-pinned.
  {
    echo "=== closeout $(date -Is) reason: $1 ==="
    for u in $TSK $WRK; do
      if systemctl status $u --no-pager >/dev/null 2>&1; then
        sudo -n systemctl stop $u 2>&1 || true
      fi
    done
    sleep 2
    for u in $TSK $WRK; do
      echo "$u: $(systemctl show $u -p ActiveState,SubState --value 2>/dev/null | tr '
' ' ')"
    done
    echo "leftover drill processes:"
    ps -eo pid,cmd | grep -E 'standin_business|worker start' | grep -v grep || echo none
    free -m | sed -n 2p
  } > $EV/closeout-$(date +%H%M%S).txt 2>&1 || true
}

die() {
  echo "FAIL($phase): $1" | tee -a $EV/$phase.log
  clear_receipts
  closeout "die: $1"
  exit 1
}

assert_unit_active() { # $1 unit $2 context
  st=$(systemctl show $1 -p ActiveState --value 2>/dev/null || echo unknown)
  sub=$(systemctl show $1 -p SubState --value 2>/dev/null || echo unknown)
  if [ "$st" != active ]; then
    journalctl -u $1 -n 8 --no-pager > $EV/$1-failure-journal.txt 2>&1 || sudo -n journalctl -u $1 -n 8 --no-pager > $EV/$1-failure-journal.txt 2>&1 || true
    die "$2: unit $1 not active (state=$st/$sub, journal pinned)"
  fi
}

census() {
  {
    echo "=== census $(date -Is) ==="
    ps -eo pid,ppid,user,rss,cmd | grep -E 'prefect|standin' | grep -v grep || echo '(no pilot processes)'
    echo '--- cgroups:'
    for pid in $(pgrep -f 'prefect|standin_business' 2>/dev/null); do
      echo "pid $pid user=$(ps -o user= -p $pid 2>/dev/null | tr -d ' '): $(cat /proc/$pid/cgroup 2>/dev/null)"
    done
    echo '--- sshd:'
    systemctl is-active ssh.service 2>/dev/null || echo unknown
    echo '--- locks:'
    lslocks 2>/dev/null | grep -iE 'first-batch|standin|overrun' || echo '(no pilot lock holders)'
    echo '--- scopes active:'
    systemctl list-units --no-legend '*.scope' 2>/dev/null || echo none
    echo '--- mem:'
    free -m | sed -n 2p
    uptime
  } > $1 2>&1
}

case $phase in

preflight)
  log "== preflight $(date -Is) =="
  if [ ! -f "$AUTH_FILE" ]; then
    die "go-clock file $AUTH_FILE absent - Owner relay of the P12-verified idle clock required"
  fi
  clock_line=$(cat $AUTH_FILE)
  log "go-clock: $clock_line"
  age=$($PY -c "
import sys
from datetime import datetime, timezone
try:
    line = open('$AUTH_FILE').read().strip().split()[0]
    t = datetime.fromisoformat(line.replace('Z', '+00:00'))
    print(int((datetime.now(timezone.utc) - t.astimezone(timezone.utc)).total_seconds()))
except Exception as e:
    print('parse-error')
" 2>/dev/null)
  if [ "$age" = parse-error ]; then
    die "go-clock first token is not an ISO timestamp: $clock_line"
  fi
  if [ "$age" -gt 2400 ] || [ "$age" -lt -120 ]; then
    die "go-clock age $age seconds outside the 2400s validity window - P12 must re-verify idle state"
  fi
  log "go-clock age $age seconds within 40min validity"
  window_end=$($PY -c "
import sys
from datetime import datetime, timezone
try:
    toks = open('$AUTH_FILE').read().strip().split()
    if len(toks) < 2:
        print('missing')
    else:
        end = datetime.fromisoformat(toks[1].replace('Z', '+00:00'))
        print(int((end.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds()))
except Exception:
    print('parse-error')
" 2>/dev/null)
  if [ "$window_end" = missing ]; then
    die "go-clock lacks the window-end ISO token (format: <idle-verified-at> <window-end>) - cannot bound the run inside the released window"
  fi
  if [ "$window_end" = parse-error ]; then
    die "go-clock window-end token is not an ISO timestamp"
  fi
  if [ "$window_end" -lt 420 ]; then
    die "go-clock window-end leaves only $window_end seconds - the ~7min drill plus closeout would not fit safely"
  fi
  log "go-clock window-end $window_end seconds ahead - drill fits inside the released window"
  hm=$(date +%H%M)
  if [ $hm -ge 530 -a $hm -lt 930 ] || [ $hm -ge 1730 -a $hm -lt 2230 ]; then
    die "inside protected window"
  fi
  # Generic non-infrastructure scope gate: any active foreign .scope is a heavy
  # task signal (P12 runs replays in transient .scope units such as
  # fp-acc-*.scope); standing docker container scopes are long-lived node
  # infrastructure and excluded, their memory still bounded by the RSS gate;
  # drill units are .service.
  scopes=$(systemctl list-units --no-legend --type=scope --state=active 2>/dev/null | grep -vE '(session-|user-|init.scope|docker-)' || true)
  if [ -n "$scopes" ]; then
    log "active scopes detected:"
    echo "$scopes" | tee -a $EV/preflight.log
    die "foreign active scope present - node is not idle by the generic scope gate"
  fi
  avail=$(awk '/MemAvailable/{print int($2/1024/1024)}' /proc/meminfo)
  log "MemAvailable: $avail GiB"
  if [ $avail -lt 3 ]; then
    die "memory headroom under 3 GiB for the 1.9 GiB B4 drill footprint (never parallel with P12 heavy)"
  fi
  heavy=$(ps -eo rss,cmd --sort=-rss | awk '$1>1500000' | grep -vE 'sshd|systemd|tailscaled|/codex|prefect server' || true)
  if [ -n "$heavy" ]; then
    log "heavy processes:"
    echo "$heavy" | tee -a $EV/preflight.log
    die "heavy non-pilot process present (>1.5G RSS) - single heavy task rule"
  fi
  $PY -c "
import sqlite3, sys
try:
    con = sqlite3.connect('file:/srv/agentdock/scheduler-first-batch/prefect-home/prefect.db?mode=ro&immutable=1', uri=True)
    print('pilot db flow runs:', con.execute('select count(*) from flow_run').fetchone()[0])
    print('pilot db deployments:', con.execute('select count(*) from deployment').fetchone()[0])
    active = con.execute('select count(*) from flow_run where state_type in (\'SCHEDULED\',\'PENDING\',\'RUNNING\',\'CANCELLING\',\'PAUSED\')').fetchone()[0]
    print('pilot db active runs:', active)
    if active:
        print('active runs present - refusing to drill beside live work'); sys.exit(3)
except Exception as e:
    print('pilot db unreadable:', e); sys.exit(2)
" 2>&1 | tee -a $EV/preflight.log || die "pilot db unreadable or empty"
  if [ -f $RUNSTATE ]; then
    if grep -q "^preflight ok $(clock_digest) " $RUNSTATE 2>/dev/null; then
      die "a chain already exists for this exact go-clock - refusing to double-run; use teardown first or ask the Owner for a fresh clock"
    fi
    log "discarding stale chain receipts from an earlier release: $(cat $RUNSTATE | tr '
' '|')"
    rm -f $RUNSTATE
  fi
  census $EV/preflight-census.txt
  log "preflight PASS"
  write_receipt preflight
  ;;

infra)
  log "== infra rebuild $(date -Is) =="
  need_receipt preflight
  check_window
  if systemctl status $SRV --no-pager >/dev/null 2>&1; then
    sudo -n systemctl stop $SRV 2>&1 | tee -a $EV/infra.log || die "systemctl stop $SRV command failed"
  else
    log "server unit $SRV not loaded - nothing to stop (post-incident consistent state)"
  fi
  for w in 1 2 3 4 5 6; do
    st=$(systemctl show $SRV -p ActiveState --value 2>/dev/null || echo unknown)
    [ "$st" != active ] && [ "$st" != deactivating ] && break
    sleep 1
  done
  sub=$(systemctl show $SRV -p SubState --value 2>/dev/null || echo unknown)
  log "server after stop: $st/$sub"
  if [ "$st" = active ]; then
    die "server still active after stop - refusing to rebuild over a live unknown-state service"
  fi
  sudo -n systemctl reset-failed $SNK $WDG 2>/dev/null || true
  prep_sha=$PREP_SHA
  if [ ! -f "$prep_sha" ]; then
    die "prep hash file $prep_sha missing - cannot verify root artifact identity"
  fi
  mismatches=0
  while read -r want file; do
    got=$(sudo -n sha256sum "$file" 2>/dev/null | awk '{print $1}' || echo unreadable)
    echo "$file want=$want got=$got" >> $EV/root-prefect-verify.txt
    if [ "$want" != "$got" ]; then mismatches=$((mismatches+1)); fi
  done < <(awk '{print $1, $2}' $prep_sha | grep -v db-shm)
  if sudo -n test -f "$ROOT_PREFECT_DIR/prefect.db-shm" 2>/dev/null; then
    echo "note: db-shm presence is runtime-dependent, excluded from identity check" >> $EV/root-prefect-verify.txt
  fi
  cat $EV/root-prefect-verify.txt | tee -a $EV/infra.log
  if [ $mismatches -gt 0 ]; then
    die "root artifact hash mismatch in $mismatches file(s) - identity uncertain; the round cannot start on unverified state"
  fi
  # attended one-shot scope per the chief planner: the legacy root artifact is
  # hash-verified for identity and otherwise left untouched. Its disposal is a
  # separate cleanup task, not part of this drill.
  log "root artifact identity verified against prep capture; left in place for the separate cleanup (no deletion in this round)"
  sudo -n systemd-run --system --unit=$SRV --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$ROOT     --property=MemoryMax=600M --property=CPUQuota=150% --property=KillMode=control-group     --property=Description='first-batch prefect server r2'     --property=Environment=PREFECT_HOME=$ROOT/prefect-home     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $ROOT/env/bin/prefect server start --host 127.0.0.1 --port 4200 > $EV/infra-server-launch.txt 2>&1 || die "systemd-run server command failed"
  sudo -n systemd-run --system --unit=$SNK --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$AD     --property=MemoryMax=100M --property=CPUQuota=50% --property=KillMode=control-group     --property=Description='first-batch alert sink r2'     --property=Environment=PILOT_ROOT=$ROOT     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $PY $AD/prefect_adapter.py sink > $EV/infra-sink-launch.txt 2>&1 || die "systemd-run sink command failed"
  sudo -n systemd-run --system --unit=$WDG --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$AD     --property=MemoryMax=200M --property=CPUQuota=50% --property=KillMode=control-group     --property=Description='first-batch watchdog r2'     --property=Environment=PILOT_ROOT=$ROOT     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $PY $AD/prefect_adapter.py watchdog --pool first-batch-pool --pending-grace 30 --running-grace 90 --interval 4 > $EV/infra-watchdog-launch.txt 2>&1 || die "systemd-run watchdog command failed"
  sleep 8
  for u in $SRV $SNK $WDG; do
    systemctl show $u -p Id,ActiveState,SubState,MainPID,User,MemoryMax,MemoryCurrent,CPUQuotaPerSecUSec,KillMode,ControlGroup,Transient,ExecMainStatus,Result 2>/dev/null > $EV/infra-$u.txt || true
    pid=$(systemctl show $u -p MainPID --value 2>/dev/null)
    if [ -n "$pid" ] && [ "$pid" != 0 ]; then
      echo "proc-cgroup: $(cat /proc/$pid/cgroup 2>/dev/null)" >> $EV/infra-$u.txt
      echo "proc-user: $(ps -o user= -p $pid 2>/dev/null | tr -d ' ')" >> $EV/infra-$u.txt
    fi
    assert_unit_active $u "infra"
    mpid=$(systemctl show $u -p MainPID --value 2>/dev/null)
    uuser=$(ps -o user= -p $mpid 2>/dev/null | tr -d ' ')
    if [ "$uuser" != agentdock ]; then
      die "unit $u running as $uuser instead of agentdock"
    fi
  done
  n=$(curl -sf -m 8 -X POST http://127.0.0.1:4200/api/flow_runs/count -H 'Content-Type: application/json' -d '{}' 2>/dev/null) || die "server api count probe failed"
  log "server flow run count: $n"
  case "$n" in
    ''|*[!0-9]*) die "server count probe non-numeric: $n";;
  esac
  if [ "$n" -lt 14 ]; then
    die "server sees only $n flow runs - wrong database binding, abort before any drill"
  fi
  deps=$(curl -sf -m 8 -X POST http://127.0.0.1:4200/api/deployments/count -H 'Content-Type: application/json' -d '{}' 2>/dev/null || echo 0)
  pools=$(curl -sf -m 8 -X POST http://127.0.0.1:4200/api/work_pools/count -H 'Content-Type: application/json' -d '{}' 2>/dev/null || echo 0)
  log "server deployments=$deps work_pools=$pools"
  if [ "$deps" -lt 1 ] || [ "$pools" -lt 1 ]; then
    die "server lacks deployments/work pools - not bound to the pilot database"
  fi
  ss -tln 2>/dev/null | grep 127.0.0.1:4200 >> $EV/infra.log || die "4200 not listening on loopback"
  ss -tln 2>/dev/null | grep 127.0.0.1:4299 >> $EV/infra.log || die "4299 sink not listening on loopback"
  log "infra PASS: control plane correct identity, correct db, loopback-only"
  write_receipt infra
  ;;

run)
  log "== controlled overrun run $(date -Is) =="
  need_receipt infra
  check_window
  RUNDIR=$EV/overrun-case
  rm -rf $RUNDIR; mkdir -p $RUNDIR
  sudo -n systemd-run --system --unit=$WRK --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$ROOT     --property=MemoryMax=600M --property=CPUQuota=100% --property=KillMode=control-group     --property=Description='first-batch isolated worker r2'     --property=Environment=PREFECT_HOME=$ROOT/prefect-home     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     --property=Environment=PILOT_ROOT=$ROOT     $P worker start --pool first-batch-pool --work-queue daily-q > $EV/run-worker-launch.txt 2>&1 || die "systemd-run worker failed"
  sleep 7
  assert_unit_active $WRK "run"
  sudo -n systemd-run --system --unit=$TSK --replace     --property=Type=exec --property=User=agentdock     --property=MemoryMax=400M --property=CPUQuota=100% --property=KillMode=control-group     --property=Description='first-batch task cgroup shell r2'     /bin/sleep infinity > $EV/run-task-launch.txt 2>&1 || die "systemd-run task shell failed"
  assert_unit_active $TSK "run"
  log "ledger: server 600 + sink 100 + watchdog 200 + worker 600 + task 400 = 1.9 GiB total drill footprint (planner-approved, never parallel with P12 heavy)"
  (
    echo 't sshd_active worker_state server_state task_mem_mb worker_mem_mb'
    for i in $(seq 1 90); do
      tm=$(cat /sys/fs/cgroup/system.slice/$TSK/memory.current 2>/dev/null || echo 0)
      tm=$((tm/1024/1024))
      wm=$(systemctl show $WRK -p MemoryCurrent --value 2>/dev/null || echo 0)
      case "$wm" in ''|'[not-set]') wm=0;; *) wm=$((wm/1024/1024));; esac
      echo "$(date +%H:%M:%S) $(systemctl is-active ssh.service 2>/dev/null) $(systemctl is-active $WRK 2>/dev/null) $(systemctl is-active $SRV 2>/dev/null) $tm $wm"
      sleep 2
    done
  ) > $EV/controlplane-probe.txt 2>&1 &
  probe_pid=$!
  log "controlplane probe pid $probe_pid"
  $P deployment run 'first-batch-daily/first-batch-daily' -p market_date=2026-11-20     -p "run_dir=$RUNDIR" -p 'extra=["--hold-seconds","8","--allocate-mb","640"]' > $EV/overrun-trigger.txt 2>&1 || die "deployment run trigger failed"
  TARGET=$($PY -c "
import json, sys, urllib.request
req = urllib.request.Request('http://127.0.0.1:4200/api/flow_runs/filter',
    data=json.dumps({'sort':'START_TIME_DESC','limit':10}).encode(), headers={'Content-Type':'application/json'})
try:
    runs = json.load(urllib.request.urlopen(req, timeout=8))
    hit = [r for r in runs if (r.get('parameters') or {}).get('run_dir') == '$RUNDIR']
    print(hit[0]['id'] + ' ' + hit[0]['name'] if len(hit) == 1 else 'AMBIGUOUS:' + str(len(hit)))
except Exception:
    print('LOOKUP-FAIL')
" 2>/dev/null)
  case "$TARGET" in
    AMBIGUOUS*|LOOKUP-FAIL|'') die "target run identity not uniquely pinned ($TARGET) after trigger - refusing to drill blind";;
  esac
  echo "$TARGET" > $EV/target-run.txt
  log "overrun triggered at $(date -Is) - target run $TARGET - 8s pre-hold then 640MB against 400M cap"
  WPID=$(systemctl show $WRK -p MainPID --value 2>/dev/null)
  if [ -z "$WPID" ] || [ "$WPID" = 0 ]; then die "worker MainPID unreadable"; fi
  MIGRATED=0
  for i in $(seq 1 22); do
    kids=$(cat /proc/$WPID/task/$WPID/children 2>/dev/null || true)
    if [ -n "$kids" ]; then
      TREE=""
      frontier="$kids"
      for depth in 1 2 3 4; do
        TREE="$TREE $frontier"
        next=""
        for fp in $frontier; do
          more=$(cat /proc/$fp/task/$fp/children 2>/dev/null || true)
          if [ -n "$more" ]; then next="$next $more"; fi
        done
        if [ -z "$next" ]; then break; fi
        frontier="$next"
      done
      COUNT=$(echo $TREE | wc -w)
      if [ $COUNT -gt 12 ]; then
        die "runner tree size $COUNT > 12 - refusing blind migration"
      fi
      idfail=""
      for pid in $TREE; do
        if [ ! -d /proc/$pid ]; then idfail="$idfail $pid(vanished)"; continue; fi
        cmd=$(ps -o cmd= -p $pid 2>/dev/null || echo gone)
        case "$cmd" in
          *scheduler-first-batch*) : ;;
          *) idfail="$idfail $pid(foreign-cmd)";;
        esac
        anc=$pid; belongs=0
        for hop in 1 2 3 4 5 6; do
          pp=$(ps -o ppid= -p $anc 2>/dev/null | tr -d ' ')
          if [ -z "$pp" ]; then break; fi
          if [ "$pp" = "$WPID" ]; then belongs=1; break; fi
          if [ "$pp" -le 1 ] 2>/dev/null; then break; fi
          anc=$pp
        done
        if [ $belongs -eq 0 ]; then idfail="$idfail $pid(not-under-worker)"; fi
      done
      if [ -n "$idfail" ]; then
        die "runner tree identity check failed:$idfail - no migration performed"
      fi
      moved=""
      failpid=""
      for pid in $TREE; do
        if echo $pid | sudo -n tee /sys/fs/cgroup/system.slice/$TSK/cgroup.procs > /dev/null 2>&1; then
          moved="$moved $pid"
        else
          failpid=$pid
          break
        fi
      done
      if [ -n "$failpid" ]; then
        {
          echo "=== partial migration recovery $(date -Is) ==="
          echo "failed pid: $failpid; rolling back:$moved"
          for pid in $moved; do
            if echo $pid | sudo -n tee /sys/fs/cgroup/system.slice/$WRK/cgroup.procs > /dev/null 2>&1; then
              echo "pid $pid rolled back: $(cat /proc/$pid/cgroup 2>/dev/null)"
            else
              echo "pid $pid rollback write failed (process may have exited): last cgroup $(cat /proc/$pid/cgroup 2>/dev/null || echo gone)"
            fi
          done
        } > $EV/migration-recovery.txt 2>&1
        die "partial migration at pid $failpid - rollback evidence pinned in migration-recovery.txt"
      fi
      misread=""
      for pid in $moved; do
        cg=$(cat /proc/$pid/cgroup 2>/dev/null || echo gone)
        case "$cg" in
          *$TSK*) : ;;
          gone) misread="$misread $pid(exited-before-verify)";;
          *) misread="$misread $pid(wrong-cgroup)";;
        esac
      done
      case "$misread" in
        *wrong-cgroup*) die "post-migration residency verification failed:$misread";;
      esac
      {
        echo "=== task cgroup memory.events before migration $(date -Is) ==="
        cat /sys/fs/cgroup/system.slice/$TSK/memory.events 2>/dev/null
      } > $EV/memory-events-before.txt 2>&1
      echo $moved | tr ' ' '
' | grep -v '^$' > $EV/migrated-pids.txt
      cnt=$(echo $moved | wc -w)
      log "migrated $cnt runner-tree pids into $TSK at $(date -Is):$moved $misread"
      MIGRATED=1
      break
    fi
    sleep 1
  done
  if [ $MIGRATED -eq 1 ]; then
    # Race closeout: the allocating standin is usually born AFTER the engine
    # runner. Sweep worker children repeatedly through the pre-hold window so
    # late-born members join the task cgroup before allocation starts.
    for sweep in $(seq 1 14); do
      sleep 1
      skids=$(cat /proc/$WPID/task/$WPID/children 2>/dev/null || true)
      [ -z "$skids" ] && continue
      for pid in $skids; do
        cg=$(cat /proc/$pid/cgroup 2>/dev/null || echo gone)
        case "$cg" in
          *$TSK*) : ;;
          gone) : ;;
          *scheduler-first-batch*) : ;;
          *)
            # descendant of the worker not yet in the task cgroup: check its
            # own children too, verify identity, migrate this pid
            cmd=$(ps -o cmd= -p $pid 2>/dev/null || echo gone)
            case "$cmd" in
              *scheduler-first-batch*)
                if echo $pid | sudo -n tee /sys/fs/cgroup/system.slice/$TSK/cgroup.procs > /dev/null 2>&1; then
                  newcg=$(cat /proc/$pid/cgroup 2>/dev/null || echo gone)
                  case "$newcg" in
                    *$TSK*)
                      echo "$pid" >> $EV/migrated-pids.txt
                      log "sweep $sweep: late member pid $pid joined $TSK ($(echo $cmd | cut -c1-50))"
                      ;;
                    *) log "sweep $sweep: pid $pid residency mismatch after write";;
                  esac
                fi
                ;;
            esac
            ;;
        esac
      done
    done
    log "migration sweep complete at $(date -Is)"
  fi
  if [ $MIGRATED -eq 0 ]; then
    die "no runner tree appeared within 22s - no valid task-cgroup evidence"
  fi
  {
    echo "=== post-migration $(date -Is) ==="
    for pid in $(cat $EV/migrated-pids.txt); do
      echo "pid $pid: $(cat /proc/$pid/cgroup 2>/dev/null || echo exited) | $(ps -o cmd= -p $pid 2>/dev/null | cut -c1-90)"
    done
    echo "--- worker main pid stays in own cgroup:"
    echo "pid $WPID: $(cat /proc/$WPID/cgroup 2>/dev/null)"
  } > $EV/post-migration-cgroups.txt 2>&1
  log "migration proof captured; overrun outcome develops over the next ~40s"
  write_receipt run
  ;;

verify)
  log "== verify $(date -Is) =="
  need_receipt run
  check_window
  RUNDIR=$EV/overrun-case
  VERDICT=$EV/verify-verdict.txt
  : > $VERDICT
  $PY -c "
import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:4200/api/flow_runs/filter',
    data=json.dumps({'sort':'START_TIME_DESC','limit':2}).encode(),
    headers={'Content-Type':'application/json'})
for r in json.load(urllib.request.urlopen(req, timeout=8)):
    msg = str((r.get('state') or {}).get('message'))[:130]
    print('run:', r['name'], r['state_type'], '|', msg)
" 2>&1 | tee $EV/platform-state.txt | tee -a $EV/verify.log || echo "VERIFY-FAIL: platform state probe error" >> $VERDICT
  trid=$(awk '{print $1}' $EV/target-run.txt 2>/dev/null || echo none)
  if [ "$trid" != none ]; then
    tstate=$($PY -c "
import json, urllib.request
try:
    r = json.load(urllib.request.urlopen('http://127.0.0.1:4200/api/flow_runs/$trid', timeout=8))
    print(r['state_type'])
except Exception:
    print('probe-error')
" 2>/dev/null)
    echo "target run $trid state: $tstate" | tee -a $EV/verify.log
    topstate=$tstate
  else
    topstate=$(grep '^run:' $EV/platform-state.txt 2>/dev/null | head -1 | awk '{print $3}' || echo none)
  fi
  case "$topstate" in
    FAILED)
      echo "verify-pass: overrun run terminal FAILED - engine survived the member kill and reported the failure itself (consistent branch)" >> $VERDICT
      ;;
    CRASHED)
      echo "verify-pass: overrun run terminal CRASHED - engine died with the runner tree; crash-loss consistency alert is mandatory and checked below" >> $VERDICT
      ;;
    *)
      echo "VERIFY-FAIL: overrun run not in expected terminal state (got $topstate)" >> $VERDICT
      ;;
  esac
  for u in $SRV $SNK $WDG $WRK; do
    st=$(systemctl show $u -p ActiveState --value 2>/dev/null || echo unknown)
    if [ "$st" = active ]; then
      echo "verify-pass: unit $u survived (active)" >> $VERDICT
    else
      echo "VERIFY-FAIL: unit $u state $st" >> $VERDICT
    fi
    systemctl show $u -p Id,ActiveState,SubState,MainPID,MemoryMax,MemoryCurrent,CPUQuotaPerSecUSec,KillMode 2>/dev/null > $EV/verify-$u.txt || true
  done
  {
    echo "=== business evidence $(date -Is) ==="
    ls -la $RUNDIR/ 2>/dev/null
    echo '--- adapter-record:'
    cat $RUNDIR/adapter-record.json 2>/dev/null | head -14 || echo '(absent)'
    echo '--- receipt present:'
    ls $RUNDIR/standin-receipt.json 2>/dev/null || echo 'no receipt (expected for OOM-killed task)'
    echo '--- allocation committed:'
    cat $RUNDIR/allocation-committed.json 2>/dev/null || echo 'never committed (killed mid-allocation)'
    echo '--- lock holders:'
    lslocks 2>/dev/null | grep overrun-case || echo 'none - lock released'
    echo '--- attempts state:'
    cat $RUNDIR/state.json 2>/dev/null
  } > $EV/business-evidence.txt 2>&1
  head -16 $EV/business-evidence.txt | tee -a $EV/verify.log || true
  if [ -e $RUNDIR/standin-receipt.json ]; then
    echo "VERIFY-FAIL: standin-receipt.json exists for an OOM-killed task - completion inconsistent with terminal state" >> $VERDICT
  else
    echo "verify-pass: no business receipt for the killed task (consistent)" >> $VERDICT
  fi
  if lslocks 2>/dev/null | grep -q overrun-case; then
    echo "VERIFY-FAIL: chain.lock still held after task death" >> $VERDICT
  else
    echo "verify-pass: business lock released" >> $VERDICT
  fi
  ORPHAN=$(ps -eo pid,ppid,cmd | awk '$2==1' | grep -E 'standin_business|prefect' | grep -v 'server start' | grep -v grep || true)
  if [ -n "$ORPHAN" ]; then
    echo "VERIFY-FAIL: orphan processes: $ORPHAN" >> $VERDICT
  else
    echo "verify-pass: no orphan runner/standin processes" >> $VERDICT
  fi
  # explicit business-subprocess accounting: the allocating standin must be
  # gone everywhere (not only ppid-1 orphans), and the adapter record must not
  # claim a clean exit-zero for an externally killed entry.
  remnant=$(pgrep -af standin_business 2>/dev/null | grep -F "$RUNDIR" || true)
  if [ -n "$remnant" ]; then
    echo "VERIFY-FAIL: allocating business subprocess still alive: $remnant" >> $VERDICT
  else
    echo "verify-pass: allocating business subprocess exited, no live remnant for this run_dir" >> $VERDICT
  fi
  if [ -f $RUNDIR/adapter-record.json ]; then
    rc=$($PY -c "import json;print(json.load(open('$RUNDIR/adapter-record.json')).get('exit_code'))" 2>/dev/null || echo probe-error)
    echo "adapter record exit_code: $rc" | tee -a $EV/verify.log
    if [ "$rc" = 0 ]; then
      echo "VERIFY-FAIL: adapter record claims exit 0 for an OOM-killed entry - classification inconsistent" >> $VERDICT
    else
      echo "verify-pass: adapter record exit_code $rc consistent with an externally killed entry" >> $VERDICT
    fi
  else
    echo "verify-pass: no adapter record (runner died before writing - expected in the engine-kill branch)" >> $VERDICT
  fi
  badrows=$(awk 'NR>1 && $2!="active"' $EV/controlplane-probe.txt 2>/dev/null | wc -l)
  rows=$(awk 'NR>1' $EV/controlplane-probe.txt 2>/dev/null | wc -l)
  if [ "$badrows" -gt 0 ]; then
    echo "VERIFY-FAIL: ssh.service read inactive in $badrows of $rows probe rows" >> $VERDICT
  elif [ "$rows" -lt 10 ]; then
    echo "VERIFY-FAIL: controlplane probe captured only $rows rows - insufficient survival evidence" >> $VERDICT
  else
    echo "verify-pass: ssh.service active in all $rows in-node probe rows" >> $VERDICT
  fi
  tail -5 $EV/controlplane-probe.txt 2>/dev/null | tee -a $EV/verify.log || true
  # OOM evidence bound to the task cgroup: oom_kill must have increased since
  # the pre-migration baseline, otherwise FAILED/CRASHED cannot be attributed
  # to the memory cap.
  {
    echo "=== task cgroup memory.events after drill $(date -Is) ==="
    cat /sys/fs/cgroup/system.slice/$TSK/memory.events 2>/dev/null || echo "cgroup gone"
    echo "--- before baseline:"
    cat $EV/memory-events-before.txt 2>/dev/null
  } > $EV/memory-events-after.txt 2>&1
  oomline=$(awk '/^oom_kill/{print $2}' /sys/fs/cgroup/system.slice/$TSK/memory.events 2>/dev/null || echo 0)
  oombase=$(awk '/^oom_kill/{print $2}' $EV/memory-events-before.txt 2>/dev/null | head -1 || echo 0)
  [ -z "$oomline" ] && oomline=0
  [ -z "$oombase" ] && oombase=0
  if [ "$oomline" -gt "$oombase" ] 2>/dev/null; then
    echo "verify-pass: task cgroup oom_kill delta $oombase -> $oomline (OOM inside the task cgroup evidenced)" >> $VERDICT
  else
    echo "VERIFY-FAIL: no oom_kill increment in the task cgroup ($oombase -> $oomline) - overrun not attributable to the memory cap" >> $VERDICT
  fi
  # alerts must bind the pinned target run: any delivered alert after the
  # trigger whose payload carries this exact run id. watchdog contract unified:
  # CRASHED (engine died too) means the platform state alone cannot represent
  # the business outcome, so a crash-loss consistency alert is mandatory; a
  # FAILED terminal state is itself the consistent report and the same binding
  # still proves the visibility chain.
  trig=$(stat -c %Y $EV/overrun-trigger.txt 2>/dev/null || echo 0)
  trid=$(awk '{print $1}' $EV/target-run.txt 2>/dev/null || echo none)
  alertbound=0
  for f in $(ls -t $ROOT/evidence/alert-spool/delivered-*.json 2>/dev/null | head -20); do
    mt=$(stat -c %Y "$f" 2>/dev/null || echo 0)
    [ "$mt" -lt "$trig" ] && continue
    hit=$($PY -c "
import json
try:
    d = json.load(open('$f'))
    if d.get('kind') != 'worker-zombie':
        print('')
    else:
        det = d.get('detail') or {}
        ids = []
        for key in ('crash_loss_without_receipt', 'crashed_with_orphan_receipt', 'findings'):
            for item in det.get(key) or []:
                if isinstance(item, dict) and item.get('run_id'):
                    ids.append(item['run_id'])
        print('hit' if '$trid' in ids else '')
except Exception:
    print('')
" 2>/dev/null)
    if [ "$hit" = hit ]; then
      echo "target-bound alert: $f" | tee -a $EV/verify.log
      alertbound=$((alertbound+1))
    fi
  done
  if [ "$alertbound" -eq 0 ]; then
    echo "VERIFY-FAIL: no sink-delivered alert bound to target run $trid after the trigger - crash-loss/visibility chain broken" >> $VERDICT
  elif [ "$alertbound" -eq 1 ]; then
    echo "verify-pass: exactly one alert bound to target run $trid delivered after trigger (single-delivery)" >> $VERDICT
  else
    echo "VERIFY-FAIL: $alertbound alerts bound to target run $trid - expected exactly one delivery for the attended one-shot drill" >> $VERDICT
  fi
  census $EV/verify-census.txt
  cat $VERDICT | tee -a $EV/verify.log
  if grep -q '^VERIFY-FAIL' $VERDICT; then
    echo "VERIFY RESULT: FAIL" | tee -a $EV/verify.log
    clear_receipts
    closeout "verify-fail"
    exit 1
  fi
  echo "VERIFY RESULT: PASS" | tee -a $EV/verify.log
  write_receipt verify
  ;;

teardown)
  log "== teardown $(date -Is) =="
  closeout "planned teardown"
  sleep 1
  LEFT=$(ps -eo pid,cmd | grep -E 'standin_business|worker start' | grep -v grep || true)
  if [ -z "$LEFT" ]; then LEFT=none; fi
  log "leftover worker/task processes: $LEFT"
  ACTIVE=$($PY -c "
import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:4200/api/flow_runs/count',
    data=json.dumps({'flow_runs':{'state':{'type':{'any_':['SCHEDULED','PENDING','RUNNING','CANCELLING']}}}}).encode(),
    headers={'Content-Type':'application/json'})
try:
    print(json.load(urllib.request.urlopen(req, timeout=6)))
except Exception as e:
    print('api-error', e)" 2>/dev/null || echo probe-error)
  log "active flow runs after teardown: $ACTIVE"
  free -m | sed -n 2p | tee -a $EV/teardown.log
  census $EV/teardown-census.txt
  # consolidate the round terminal state: units, platform counts, verdict,
  # oom evidence and business evidence in one pinned file
  {
    echo "=== round final state $(date -Is) ==="
    echo "chain receipts: $(cat $RUNSTATE 2>/dev/null || echo none)"
    echo "target run: $(cat $EV/target-run.txt 2>/dev/null || echo none)"
    echo "verify verdict:"
    cat $EV/verify-verdict.txt 2>/dev/null || echo '(no verdict)'
    echo "oom evidence delta:"
    cat $EV/memory-events-after.txt 2>/dev/null | head -12
    echo "business evidence:"
    cat $EV/business-evidence.txt 2>/dev/null | head -16
  } > $EV/round-final-state.txt 2>&1
  clear_receipts
  log 'teardown complete; chain closed; server/sink/watchdog retained as loopback observation plane'
  ;;

*)
  echo "unknown phase $phase - use preflight|infra|run|verify|teardown"
  exit 64
  ;;
esac

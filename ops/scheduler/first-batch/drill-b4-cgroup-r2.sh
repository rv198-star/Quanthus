#!/bin/bash
# B4-cgroup r2 drill driver (round scheduler-prefect-first-batch-b4-cgroup-20261130-r2).
#
# What this proves: a Worker and its task run in SEPARATE transient systemd
# services with MemoryMax/CPUQuota/KillMode=control-group; a controlled task
# memory overrun kills only the task side while sshd, the SSH control session,
# the Prefect server, sink, watchdog and the Worker stay usable; business
# lock/receipt/platform state stay consistent and an alert is delivered.
# The control plane itself is rebuilt with User=agentdock + WorkingDirectory +
# PREFECT_HOME/PREFECT_API_URL, replacing the round-1 root/empty-DB deviation,
# and /root/.prefect is hash-verified then reclaimed.
#
# HARD GATES enforced in preflight:
#   - Owner-relayed P12 idle go-clock file must exist
#   - never inside 05:30-09:30 / 17:30-22:30 CST
#   - no other heavy (>1.5G RSS) process; MemAvailable headroom for the 1G slot
#   - B4 slot: worker 600M + task 400M = exactly 1 GiB MemoryMax sum
#
# Phases: preflight | infra | run | verify | teardown
set -u
ROOT=/srv/agentdock/scheduler-first-batch
export PREFECT_HOME=$ROOT/prefect-home
export PREFECT_API_URL=http://127.0.0.1:4200/api
PY=$ROOT/env/bin/python
P=$ROOT/env/bin/prefect
AD=$ROOT/adapter
EV=$ROOT/evidence/b4-cgroup-r2
mkdir -p $EV

SRV=sched-fb-server.service
SNK=sched-fb-sink.service
WDG=sched-fb-watchdog.service
WRK=sched-fb-worker.service
TSK=sched-fb-task.service

phase=$1

say() { echo "$@" | tee -a $EV/$phase.log; }

unit_props() {
  systemctl show $1 -p Id,ActiveState,SubState,MainPID,User,MemoryMax,MemoryCurrent,CPUQuotaPerSecUSec,KillMode,ControlGroup,Transient,ExecMainStatus,Result 2>/dev/null > $2
  pid=$(systemctl show $1 -p MainPID --value 2>/dev/null)
  if [ -n "$pid" ] && [ "$pid" != 0 ]; then
    echo "proc-cgroup: $(cat /proc/$pid/cgroup 2>/dev/null)" >> $2
    echo "proc-user: $(ps -o user= -p $pid 2>/dev/null | tr -d ' ')" >> $2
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
    systemctl is-active ssh.service 2>/dev/null
    echo '--- locks:'
    lslocks 2>/dev/null | grep -iE 'first-batch|standin|overrun' || echo '(no pilot lock holders)'
    echo '--- mem:'
    free -m | sed -n 2p
    uptime
  } > $1 2>&1
}

case $phase in

preflight)
  say "== preflight $(date -Is) =="
  AUTH=/srv/agentdock/scheduler-first-batch/evidence/b4-cgroup/b4-r2-go-clock.txt
  if [ ! -f "$AUTH" ]; then
    say "BLOCKED: go-clock file $AUTH absent - wait for the Owner relayed P12-verified idle clock"
    exit 2
  fi
  say "go-clock: $(cat $AUTH)"
  hm=$(date +%H%M)
  if [ $hm -ge 530 -a $hm -lt 930 ] || [ $hm -ge 1730 -a $hm -lt 2230 ]; then
    say "BLOCKED: inside protected window"; exit 2
  fi
  if systemctl list-units --no-legend 'serial-final*' 'corrupt*' 2>/dev/null | grep -q .; then
    say "BLOCKED: P12 units still active:"
    systemctl list-units --no-legend 'serial-final*' 'corrupt*' 2>/dev/null | tee -a $EV/preflight.log
    exit 2
  fi
  avail=$(awk '/MemAvailable/{print int($2/1024/1024)}' /proc/meminfo)
  say "MemAvailable: $avail GiB"
  if [ $avail -lt 3 ]; then
    say "BLOCKED: memory headroom under 3 GiB for the 1 GiB B4 slot"; exit 2
  fi
  heavy=$(ps -eo rss,cmd --sort=-rss | awk '$1>1500000 && !/sshd|systemd|tailscaled|codex|prefect server/' | head -2)
  if [ -n "$heavy" ]; then
    say "BLOCKED: heavy non-pilot process present:"
    say "$heavy"
    exit 2
  fi
  $PY -c "
import sqlite3, sys
try:
    con = sqlite3.connect('file:/srv/agentdock/scheduler-first-batch/prefect-home/prefect.db?mode=ro&immutable=1', uri=True)
    print('pilot db flow runs:', con.execute('select count(*) from flow_run').fetchone()[0])
    print('pilot db deployments:', con.execute('select count(*) from deployment').fetchone()[0])
except Exception as e:
    print('BLOCKED pilot db:', e); sys.exit(2)
" 2>&1 | tee -a $EV/preflight.log
  census $EV/preflight-census.txt
  say "preflight PASS"
  ;;

infra)
  say "== infra rebuild $(date -Is) =="
  say "1) stop round-1 deviation server"
  sudo -n systemctl stop $SRV 2>&1 | tee -a $EV/infra.log
  sudo -n systemctl reset-failed $SNK $WDG 2>/dev/null
  say "2) hash-verify then reclaim /root/.prefect"
  sudo -n sha256sum /root/.prefect/prefect.db /root/.prefect/prefect.db-wal /root/.prefect/memo_store.toml 2>/dev/null | tee $EV/root-prefect-final-sha256.txt | tee -a $EV/infra.log
  sudo -n rm -rf /root/.prefect && say "root artifact reclaimed"
  say "3) start control plane with correct identity"
  sudo -n systemd-run --system --unit=$SRV --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$ROOT     --property=MemoryMax=600M --property=CPUQuota=150% --property=KillMode=control-group     --property=Description='first-batch prefect server r2'     --property=Environment=PREFECT_HOME=$ROOT/prefect-home     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $ROOT/env/bin/prefect server start --host 127.0.0.1 --port 4200 2>&1 | tee -a $EV/infra.log
  sudo -n systemd-run --system --unit=$SNK --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$AD     --property=MemoryMax=100M --property=CPUQuota=50% --property=KillMode=control-group     --property=Description='first-batch alert sink r2'     --property=Environment=PILOT_ROOT=$ROOT     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $PY $AD/prefect_adapter.py sink 2>&1 | tee -a $EV/infra.log
  sudo -n systemd-run --system --unit=$WDG --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$AD     --property=MemoryMax=200M --property=CPUQuota=50% --property=KillMode=control-group     --property=Description='first-batch watchdog r2'     --property=Environment=PILOT_ROOT=$ROOT     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     $PY $AD/prefect_adapter.py watchdog --pool first-batch-pool --pending-grace 30 --running-grace 90 --interval 4 2>&1 | tee -a $EV/infra.log
  sleep 8
  for u in $SRV $SNK $WDG; do unit_props $u $EV/infra-$u.txt; done
  say '--- health:'
  curl -s -m 5 http://127.0.0.1:4200/api/health 2>&1 | tee -a $EV/infra.log; echo
  n=$(curl -s -m 8 -X POST http://127.0.0.1:4200/api/flow_runs/count -H 'Content-Type: application/json' -d '{}' 2>/dev/null)
  say "server-side flow run count (must be 14+, proves correct db): $n"
  ss -tln 2>/dev/null | grep -E ':(4200|4299)' | tee -a $EV/infra.log
  ;;

run)
  say "== controlled overrun run $(date -Is) =="
  RUNDIR=$EV/overrun-case
  rm -rf $RUNDIR; mkdir -p $RUNDIR
  sudo -n systemd-run --system --unit=$WRK --replace     --property=Type=exec --property=User=agentdock     --property=WorkingDirectory=$ROOT     --property=MemoryMax=600M --property=CPUQuota=100% --property=KillMode=control-group     --property=Description='first-batch isolated worker r2'     --property=Environment=PREFECT_HOME=$ROOT/prefect-home     --property=Environment=PREFECT_API_URL=http://127.0.0.1:4200/api     --property=Environment=PILOT_ROOT=$ROOT     $P worker start --pool first-batch-pool --work-queue daily-q 2>&1 | tee -a $EV/run.log
  sleep 7
  unit_props $WRK $EV/run-worker-props.txt
  grep -q ActiveState=active $EV/run-worker-props.txt || { say "BLOCKED: worker unit not active"; exit 2; }
  sudo -n systemd-run --system --unit=$TSK --replace     --property=Type=exec --property=User=agentdock     --property=MemoryMax=400M --property=CPUQuota=100% --property=KillMode=control-group     --property=Description='first-batch task cgroup shell r2'     /bin/sleep infinity 2>&1 | tee -a $EV/run.log
  unit_props $TSK $EV/run-task-props.txt
  say "worker 600M + task 400M = 1.0 GiB B4 slot"
  (
    echo 't sshd_active worker_state server_state task_mem_mb worker_mem_mb'
    for i in $(seq 1 90); do
      tm=$(cat /sys/fs/cgroup/system.slice/$TSK/memory.current 2>/dev/null || echo x)
      if [ "$tm" != x ]; then tm=$((tm/1024/1024)); fi
      wm=$(systemctl show $WRK -p MemoryCurrent --value 2>/dev/null)
      case "$wm" in ''|'[not-set]') wm=x;; *) wm=$((wm/1024/1024));; esac
      echo "$(date +%H:%M:%S) $(systemctl is-active ssh.service 2>/dev/null) $(systemctl is-active $WRK 2>/dev/null) $(systemctl is-active $SRV 2>/dev/null) $tm $wm"
      sleep 2
    done
  ) > $EV/controlplane-probe.txt 2>&1 &
  say "controlplane probe pid $!"
  $P deployment run 'first-batch-daily/first-batch-daily' -p market_date=2026-11-20     -p "run_dir=$RUNDIR" -p 'extra=["--hold-seconds","8","--allocate-mb","768"]' > $EV/overrun-trigger.txt 2>&1
  say "overrun triggered at $(date -Is) - 8s pre-hold then 768MB at ~80MB/s against 400M task cap"
  WPID=$(systemctl show $WRK -p MainPID --value 2>/dev/null)
  MIGRATED=0
  for i in $(seq 1 22); do
    kids=$(cat /proc/$WPID/task/$WPID/children 2>/dev/null)
    if [ -n "$kids" ]; then
      TREE=""
      frontier="$kids"
      for depth in 1 2 3 4; do
        TREE="$TREE $frontier"
        next=""
        for fp in $frontier; do
          more=$(cat /proc/$fp/task/$fp/children 2>/dev/null)
          if [ -n "$more" ]; then next="$next $more"; fi
        done
        if [ -z "$next" ]; then break; fi
        frontier="$next"
      done
      COUNT=$(echo $TREE | wc -w)
      if [ $COUNT -le 12 ] && [ $COUNT -ge 1 ]; then
        OK=1
        for pid in $TREE; do
          echo $pid | sudo -n tee /sys/fs/cgroup/system.slice/$TSK/cgroup.procs > /dev/null 2>&1 || OK=0
        done
        if [ $OK -eq 1 ]; then
          echo $TREE | tr ' ' '
' > $EV/migrated-pids.txt
          say "migrated $COUNT runner-tree pids into $TSK at $(date -Is):$TREE"
          MIGRATED=1
          break
        fi
      else
        say "runner tree size $COUNT outside 1..12 - refusing blind migration"
        exit 3
      fi
    fi
    sleep 1
  done
  if [ $MIGRATED -eq 0 ]; then
    say "BLOCKED: no runner tree migrated within 22s - no valid task-cgroup evidence"
    exit 3
  fi
  {
    echo "=== post-migration $(date -Is) ==="
    for pid in $(cat $EV/migrated-pids.txt); do
      echo "pid $pid: $(cat /proc/$pid/cgroup 2>/dev/null) | $(ps -o cmd= -p $pid 2>/dev/null | cut -c1-90)"
    done
    echo "--- worker main pid stays in own cgroup:"
    echo "pid $WPID: $(cat /proc/$WPID/cgroup 2>/dev/null)"
  } > $EV/post-migration-cgroups.txt 2>&1
  say "migration proof captured; overrun outcome develops over the next ~40s"
  ;;

verify)
  say "== verify $(date -Is) =="
  RUNDIR=$EV/overrun-case
  $PY -c "
import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:4200/api/flow_runs/filter',
    data=json.dumps({'sort':'START_TIME_DESC','limit':2}).encode(),
    headers={'Content-Type':'application/json'})
for r in json.load(urllib.request.urlopen(req, timeout=8)):
    msg = str((r.get('state') or {}).get('message'))[:130]
    print('run:', r['name'], r['state_type'], '|', msg)
" 2>&1 | tee $EV/platform-state.txt | tee -a $EV/verify.log
  for u in $SRV $SNK $WDG $WRK $TSK; do
    say "unit $u: $(systemctl show $u -p ActiveState,SubState,MainPID --value 2>/dev/null | tr '
' ' ')"
  done
  {
    echo "=== business evidence $(date -Is) ==="
    ls -la $RUNDIR/ 2>/dev/null
    echo '--- adapter-record:'
    cat $RUNDIR/adapter-record.json 2>/dev/null | head -14
    echo '--- receipt present:'
    ls $RUNDIR/standin-receipt.json 2>/dev/null || echo 'no receipt (expected for OOM-killed task)'
    echo '--- allocation committed:'
    cat $RUNDIR/allocation-committed.json 2>/dev/null || echo 'never committed (killed mid-allocation)'
    echo '--- lock holders:'
    lslocks 2>/dev/null | grep overrun-case || echo 'none - lock released'
    echo '--- attempts state:'
    cat $RUNDIR/state.json 2>/dev/null
  } > $EV/business-evidence.txt 2>&1
  head -16 $EV/business-evidence.txt | tee -a $EV/verify.log
  ORPHAN=$(ps -eo pid,ppid,cmd | awk '$2==1' | grep -E 'standin_business|prefect' | grep -v 'server start' | grep -v grep)
  if [ -z "$ORPHAN" ]; then ORPHAN=clean; fi
  say "orphans: $ORPHAN"
  say '--- controlplane probe tail:'
  tail -5 $EV/controlplane-probe.txt 2>/dev/null | tee -a $EV/verify.log
  badrows=$(awk 'NR>1 && $2!="active"' $EV/controlplane-probe.txt 2>/dev/null | wc -l)
  if [ "$badrows" -gt 0 ]; then
    say "SSH-PROBE-FAIL: ssh.service read inactive in $badrows probe rows"
  else
    say 'in-node probe: ssh.service stayed active in every row'
  fi
  say '--- watchdog + alerts:'
  ls -t $ROOT/evidence/alert-spool/delivered-*.json 2>/dev/null | head -3 | tee -a $EV/verify.log
  latest=$(ls -t $ROOT/evidence/alert-spool/delivered-*.json 2>/dev/null | head -1)
  if [ -n "$latest" ]; then
    $PY -c "
import json
d=json.load(open('$latest'))
print('latest delivered alert:', d.get('kind'), '|', str(d.get('subject'))[:110])
" 2>/dev/null | tee -a $EV/verify.log
  fi
  $PY -c "
import pathlib
run = pathlib.Path('$RUNDIR')
started = (run/'state.json').exists() or (run/'chain.lock').exists()
receipt = (run/'standin-receipt.json').exists()
print('consistency inputs: business_started=%s receipt=%s' % (started, receipt))
" 2>/dev/null | tee -a $EV/verify.log
  census $EV/verify-census.txt
  say 'verify capture complete'
  ;;

teardown)
  say "== teardown $(date -Is) =="
  sudo -n systemctl stop $TSK $WRK 2>&1 | tee -a $EV/teardown.log
  sleep 3
  LEFT=$(ps -eo pid,cmd | grep -E 'standin_business|worker start' | grep -v grep)
  if [ -z "$LEFT" ]; then LEFT=none; fi
  say "leftover worker/task processes: $LEFT"
  ACTIVE=$($PY -c "
import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:4200/api/flow_runs/count',
    data=json.dumps({'flow_runs':{'state':{'type':{'any_':['SCHEDULED','PENDING','RUNNING','CANCELLING']}}}}).encode(),
    headers={'Content-Type':'application/json'})
try:
    print(json.load(urllib.request.urlopen(req, timeout=6)))
except Exception as e:
    print('api-error', e)" 2>/dev/null)
  say "active flow runs after teardown: $ACTIVE"
  free -m | sed -n 2p | tee -a $EV/teardown.log
  census $EV/teardown-census.txt
  say 'teardown complete; server/sink/watchdog retained as loopback observation plane'
  ;;

*)
  echo "unknown phase $phase - use preflight|infra|run|verify|teardown"
  exit 64
  ;;
esac

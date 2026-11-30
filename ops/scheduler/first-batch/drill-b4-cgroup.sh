#!/bin/bash
# B4-cgroup drill: worker/task in independent systemd scopes with MemoryMax/CPUQuota.
# NOT to be run before P12 idle confirmation; outside 05:30-09:30 and 17:30-22:30 CST;
# one heavy task at a time. See first-batch/delivery/B4-SSH-CGROUP-ADDENDUM.md.
set -u
ROOT=/srv/agentdock/scheduler-first-batch
export PREFECT_HOME=$ROOT/prefect-home
export PREFECT_API_URL=http://127.0.0.1:4200/api
P=$ROOT/env/bin/prefect
EV=$ROOT/evidence/b4-cgroup
mkdir -p $EV
WORKER_SCOPE=sched-fb-worker.scope
INFRA_SCOPE_NOTE="infra currently runs under ssh.service; optional migration recorded"

phase=${1:?prepare|start-worker|inject|verify|teardown}

record_cgroups() {
  local out=$1
  {
    echo "=== cgroup record $(date -u +%H:%M:%S) UTC ==="
    for pid in $(pgrep -f "prefect server start" | head -1) $(pgrep -f "prefect_adapter.py sink" | head -1) $(pgrep -f "prefect_adapter.py watchdog" | head -1) $(pgrep -f "worker start" | head -3) $(pgrep -x sshd | head -2) $$; do
      [ -n "$pid" ] && echo "pid $pid: $(cat /proc/$pid/cgroup 2>/dev/null) | $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-70)"
    done
    echo "--- scope properties:"
    systemctl show $WORKER_SCOPE -p MemoryMax -p CPUQuotaPerSecUSec -p KillMode -p ControlGroup -p ActiveState 2>/dev/null || echo "worker scope absent"
    echo "--- sshd service:"
    systemctl show ssh.service -p MemoryMax -p CPUQuotaPerSecUSec -p KillMode -p ActiveState -p MainPID 2>/dev/null | head -5
  } >> "$out"
}

case "$phase" in
prepare)
  record_cgroups $EV/pre-cgroups.txt
  echo "prepared at $(date -u +%H:%M:%S); worker scope $WORKER_SCOPE not started"
  ;;
start-worker)
  # One single worker inside its own scope, capped well under the 1GB task rule.
  sudo -n systemd-run --system --scope --unit=$WORKER_SCOPE \
    --property=MemoryMax=700M --property=CPUQuota=100% \
    --property=KillMode=control-group \
    --property=Description="scheduler-first-batch isolated worker scope" \
    $ROOT/env/bin/prefect worker start --pool first-batch-pool --work-queue daily-q > $EV/worker-scope-launch.log 2>&1
  sleep 6
  record_cgroups $EV/worker-scope-cgroups.txt
  systemctl show $WORKER_SCOPE -p MemoryMax -p CPUQuotaPerSecUSec -p KillMode -p ActiveState 2>&1 | tee $EV/worker-scope-props.txt
  ;;
inject)
  # Controlled memory overrun inside the worker scope's cgroup.
  # The stand-in allocates ~1.5GB across 90s, exceeding the scope's 700MB cap.
  record_cgroups $EV/pre-inject-cgroups.txt
  $P deployment run 'first-batch-daily/first-batch-daily' -p market_date=2026-11-20 \
    -p "run_dir=$EV/overrun-case" -p 'extra=["--hold-seconds","90","--allocate-mb","1500"]' >/dev/null 2>&1
  echo "overrun task triggered at $(date -u +%H:%M:%S)" | tee $EV/overrun-trigger.txt
  ;;
verify)
  record_cgroups $EV/post-inject-cgroups.txt
  python3 - <<'PYEOF'
import json, urllib.request, pathlib
api = "http://127.0.0.1:4200/api"
req = urllib.request.Request(f"{api}/flow_runs/filter", data=json.dumps({"sort":"START_TIME_DESC","limit":2}).encode(), headers={"Content-Type":"application/json"})
for r in json.load(urllib.request.urlopen(req, timeout=8)):
    print(r["name"], r["state_type"], r.get("state_name"), "| msg:", str((r.get("state") or {}).get("message"))[:110])
base = pathlib.Path("/srv/agentdock/scheduler-first-batch/evidence/b4-cgroup/overrun-case")
print("business files:", sorted(p.name for p in base.iterdir()) if base.exists() else "none")
spool = pathlib.Path("/srv/agentdock/scheduler-first-batch/evidence/alert-spool")
alerts = sorted(spool.glob("delivered-*.json"))
print("alerts total:", len(alerts))
if alerts:
    d = json.loads(alerts[-1].read_text())
    print("latest:", d.get("kind"), "|", str(d.get("subject"))[:80], "|", d.get("sent_at"))
PYEOF
  systemctl show $WORKER_SCOPE -p ActiveState -p MemoryCurrent 2>/dev/null | head -3
  echo "--- ssh/control-plane probe from this same session: OK (you are reading this)"
  ;;
teardown)
  sudo -n systemctl stop $WORKER_SCOPE 2>&1 | head -1
  python3 - <<'PYEOF'
import json, urllib.request, pathlib
api = "http://127.0.0.1:4200/api"
req = urllib.request.Request(f"{api}/flow_runs/filter", data=json.dumps({"flow_runs":{"state":{"type":{"any_":["SCHEDULED","PENDING","RUNNING","CANCELLING"]}}}}).encode(), headers={"Content-Type":"application/json"})
print("active runs:", len(json.load(urllib.request.urlopen(req, timeout=8))))
PYEOF
  ps aux | grep -E "standin_business" | grep -v grep | wc -l | xargs echo "orphan business procs:"
  record_cgroups $EV/teardown-cgroups.txt
  ;;
esac


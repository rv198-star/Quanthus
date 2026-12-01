# First-batch scheduler adapter (Prefect 3.9.5 OSS)

Bounded pilot infrastructure for the Quanthus scheduler migration first
batch: CN02 single-node P11 #541 fixed precomputation reproduction. This
directory carries the versioned adapter layer required by the migration
plan's blocker list; it is not a business module and never rewrites data
admission, PIT or business state. Business receipts remain the authority.

## Contents

- `prefect_adapter.py` — adapter library and services:
  - three-layer idempotency classification (concurrent business-lock refusal,
    completed-key serial short-circuit, platform idempotency key) mapping to
    distinct Completed/Skipped/RejectedDuplicate outcomes;
  - pool/queue stop-intake (PATCH paused) and full-pool cleanup drill with
    zero-activity verification;
  - Submitting/Running worker-zombie watchdog with auto CRASHED disposal and
    alert, plus consistency audits for both directions: orphan-receipt
    (platform crashed but the business finished) and crash-loss (platform
    terminal yet the business started and left no terminal artifact);
  - loopback webhook alert sink with durable spool receipts.
- `first_batch_flows.py` — Prefect flows delivering the business entries.
- `standin_business.py` — simulated-contract business stand-in for platform
  mechanics drills (never a substitute for real admission conclusions).
- `factor541_entry.py` — real #541 entry: input member verification, frozen
  budget assembly, fixed-runtime invocation and receipt/READY verification.

`drill-b4-cgroup-r2.sh` — B4 cgroup-isolation drill driver (r2): control
  plane rebuilt as transient systemd services with User=agentdock,
  WorkingDirectory, PREFECT_HOME/PREFECT_API_URL; worker and task in separate
  cgroups (600M + 400M = the 1 GiB slot); controlled memory overrun with
  sshd/control-plane survival, lock/receipt consistency and alert evidence.
  Run only with an Owner-relayed P12 idle go-clock; preflight refuses inside
  05:30-09:30 / 17:30-22:30 CST, while P12 units are active, or without
  memory headroom.

## Isolation contract

All services bind loopback only. PILOT_ROOT, UV/PIP caches and TMPDIR point
at the isolated root on the node. 17:30-22:30 CST daily-window: no heavy
runs, no SIGKILL drills. Production systemd for #724 is untouched.


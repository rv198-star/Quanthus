# CN01 independent Astock Daily deployment

Work items: [Astock 0.9.11 / #789](../work-items/astock-0911-channel-registry.md) and
[Astock 0.9.12 / #797](https://github.com/rv198-star/Quanthus/issues/797).
Use the separate [credential loader](../design/secrets-management.md) for keyed
vendor jobs. The BaoStock Daily path uses the public anonymous session.

The `astock-daily.timer` wakes `astock-daily@scheduled.service` at 17:30
Asia/Shanghai every calendar day. The collector resolves `scheduled` to
today in Shanghai and checks the node's shared A-share Parquet calendar at
`/srv/quanthus/data/source/calendar/ref_trading_calendar.parquet`. A closed
session logs `SKIPPED_NON_TRADING_DAY` and exits successfully before reading the
roster, starting a container, or creating a package, so there is no notification
for that session. Missing, invalid, or conflicting calendar data stops the run
with a calendar error. Keep calendar coverage current. Missed timer events do
not replay at boot; a manual backfill uses `astock-daily@YYYY-MM-DD.service` and
checks that explicit date against the same calendar.

The companion `astock-tdx.timer` wakes `astock-tdx@scheduled.service` at
16:23 Asia/Shanghai on the same calendar-day cadence. On an open day it uses
the pinned Astock image to download the official TDX package once and stores
the package and its SHA-bound presence receipt under
`/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/<YYYYMMDD>/`.
The receipt classifies each roster symbol as `PRESENT_PRICED`, `PRESENT_ZERO`,
`ABSENT` or `UNKNOWN`. A closed date exits before the image starts and sends no
TDX task mail.

On an open day the scheduled job has one initial round and up to ten retries,
with at least ten minutes from the end of one round to the start of the next.
Retries reuse verified sub-batches; `retry.json` binds the inputs and keeps the
same round count across restarts. A conflicting checkpoint or unconfirmed
container stop blocks further automatic dispatch for that date. At 21:00
Asia/Shanghai the collector stops dispatching, terminates any timed-out batch,
and does not publish an incomplete release. If the retry budget runs out early,
the collector waits until 21:00 to record the failure and request one failure
email. The immutable event and mail receipt are kept separately under
`/srv/quanthus/receipts/cn01-daily-collection/`. Manual dated backfills share
the same retry loop: they use the stable `astock-daily-<date>-manual` working
directory with the identity-bound checkpoint, reuse verified batches across
restarts, amplify TDX-positive 1d rows with the same budget rules, and stop
after the bounded rounds without any wall-clock window. Manual dated backfills do not
send this scheduled deadline notification.

When a verified TDX receipt is available, the collector retains successful
BaoStock rows and re-dispatches only unresolved requests. A 1d `EMPTY` or
`FAILED` row with `PRESENT_PRICED` evidence remains eligible through the full
17:30–21:00 window. `PRESENT_ZERO` stops pointless retries for that 1d row.
The TDX package supplies existence evidence and the retry decision. BaoStock
remains the published data source, and its 5m requests keep their own contract.

When no verified TDX receipt is available the collector falls back to the
legacy batch-level collector with the ordinary 11-round budget. The boundary
of that fallback is explicit: every round re-dispatches every unresolved
batch in full, including rows that already succeeded, because the legacy
collector validates whole batches rather than individual rows. A batch
containing any FAILED row is rejected as a whole and archived under
incomplete/ before the next round re-collects it. This is deliberately
conservative - without existence evidence the collector cannot tell a
retryable gap from a permanently absent row - but it means retry rounds
without TDX evidence cost more BaoStock requests than the TDX-guided path.
Installing the 16:23 TDX timer is therefore part of the deployment, not an
optional extra.

For deployment, stage `ops/systemd/astock-daily.timer` and
`ops/systemd/astock-tdx.timer`, and replace the active
`0911-paths.conf` drop-in with the one under `ops/systemd/astock-daily@.service.d/`.
Install the 0.9.12 TDX runner and its `0912-paths.conf` drop-in under
`ops/systemd/astock-tdx@.service.d/`.
Install the runner, collector, credential loader and mail helper under
`/srv/quanthus/code/releases/<quanthus-commit>/astock-daily/`, then point
`/srv/quanthus/code/current/astock-daily` at that immutable release. Runtime
locks remain under `/srv/quanthus/run/astock-daily/`; per-job retry state
stays with its working data under `/srv/quanthus/work/`.
Populate `/srv/quanthus/config/node/cn01/astock-daily/astock-daily.env` from the example, using
the approved Python environment with PyArrow and pinning the image digest,
source commit and roster SHA-256. Stage `vendor_credentials.py` and
`p10_operational_mail.py` beside the collector. Set the approved Resend
sender and recipients in `astock-daily.env`; the loader reads the Resend key
from the shared secret store only on cutoff failure. The container still uses
`python -m astock.baostock_lane fetch-batch`; the 16:23 task uses
`python -m astock.tdx presence`. A failed batch or TDX package retains its job
under `/srv/quanthus/work/` or the TDX receipt directory for diagnosis.

- A complete, checked job moves to
  `/srv/quanthus/data/daily/releases/<release-id>/` with `package/READY`.
- The sole mutable data selector is
  `/srv/quanthus/data/daily/current/CURRENT.json`. It binds the release
  manifest hash and advances only after an immutable directory is installed.
- The existing CN01-to-OCI-US sync reads `releases/*/package/READY`, assembles
  the existing manifest member format, and preserves its sent-receipt ledger.
  Cut over its source root with the writer. Historical sealed runs stay in
  their original directories.

## Manual intervention after the round budget is exhausted

Both paths stop permanently once their round budget is spent: the checkpoint
pins the round count against the immutable inputs, and re-running the same
command with the same inputs exits immediately with DAILY_MANUAL_INCOMPLETE
(manual) or after the next cutoff failure event (scheduled). This is a
deliberate bound, not a lockout bug. The operator runbook is:

1. Read the state first. Inspect work/astock-daily-<date>-manual/retry.json
   (or -scheduled) for rounds consumed, unsafe_to_resume and retry_at, then
   count verified batches: ls work/astock-daily-<date>-*/batch-*/stdout.json.
   Rows are complete only when every batch has a verified stdout.json.
2. If unsafe_to_resume is set, do not restart anything. A container stop was
   unconfirmed; first reconcile docker ps -a against the job name prefix
   astock-daily-<date>- and remove stale containers manually with
   sudo docker rm -f <name>. Only after that reconciliation may the
   checkpoint be reset as in step 3 - clearing the flag while a container
   might still be writing risks two workers sharing one evidence directory.
3. To retry with the same inputs, delete the retry.json checkpoint in the
   existing manual working directory. Verified batch stdout.json files are
   reused, so only unresolved rows are re-collected. Never edit rounds back
   by hand; deleting the checkpoint is the supported reset because it re-derives
   state from verified evidence instead of trusting a rewritten counter.
4. To force a completely fresh collection, delete the whole
   work/astock-daily-<date>-manual directory (or pass a different pinned
   image/source revision, which makes the checkpoint conflict explicit).
5. A manual backfill never reuses the scheduled working directory of the
   same date: the scheduled and manual namespaces are separate, so a manual
   rescue of a failed scheduled run re-collects everything. Reusing scheduled
   progress in a manual run is a possible future enhancement, not current behavior.
   Check whether the release already exists first - collection_loop returns
   an already-verified release for the same inputs without re-collecting.
6. If a batch keeps failing across rounds, pull its evidence before deleting
   anything: work/astock-daily-<date>-*/batch-NNN/evidence/ holds the pinned
   receipts, and attempts/round-*/batch-NNN/ holds earlier failed rounds.
   Preserve these under receipts/ if the failure needs a later audit.

The dedicated Astock unit does not use the retired Quanthus DWD unit's
`daily.env`. Its Base, News, and legacy pointers are separate. If rolling back
the Astock deployment, restore the prior unit/config and sync source together;
preserve any admitted releases and their last verified selector.

CN02 provides the on-demand Astock CLI, and OCI-US provides the native ARM64
CLI plus Daily admission. Install `astock-container.sh` and the shared
credential loader in the immutable `code/releases/<quanthus-commit>/astock`
directory, with `code/current/astock` pointing there. The launcher reads the node
image digest from `config/node/<node>/astock/astock.env` and uses `work/astock`
for CLI outputs, all under `/srv/quanthus`. Example:

```sh
/srv/quanthus/code/current/astock/astock-container.sh --offline -- -m astock.evidence_cli --help
```

Pass one or more explicit `--provider ID` arguments for authenticated CLI
commands. The loader reads `config/secrets/vendor-keys.json` as the service
account. The node image config contains no credential values. CN02 and OCI-US
do not run a parallel Daily collector.

On OCI-US stage `oci_astock_daily_receive.py`, `oci_astock_daily_mail.py` and
`vendor_credentials.py` in the versioned `astock-daily` directory. Keep the
existing relay path `/usr/local/libexec/quanthus-daily-receive.py` pointing to the
versioned receiver via `code/current/astock-daily`. The receiver runs as
`agentdock`, reads non-secret mail settings from
`config/node/oci-us/astock-daily/mail.env`, and loads Resend through the same
secrets loader. New releases use `data/daily/releases/<release-id>/` with
`package/READY` and `current/CURRENT.json`; relay events and mail receipts are
kept under `receipts/oci-us-daily-sync`. The receiver lock serializes selector
updates and notification across relay retries. Replays of sealed dated
packages leave those packages in place.

# CN01 independent Astock Daily deployment

Work item: [Astock 0.9.11 / #789](../work-items/astock-0911-channel-registry.md).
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

On an open day the scheduled job has one initial round and up to ten retries,
with at least ten minutes from the end of one round to the start of the next.
Retries reuse verified sub-batches; `retry.json` binds the inputs and keeps the
same round count across restarts. A conflicting checkpoint or unconfirmed
container stop blocks further automatic dispatch for that date. At 21:00
Asia/Shanghai the collector stops dispatching, terminates any timed-out batch,
and does not publish an incomplete release. If the retry budget runs out early,
the collector waits until 21:00 to record the failure and request one failure
email. The immutable event and mail receipt are kept separately under
`/srv/quanthus/receipts/cn01-daily-collection/`. Manual dated backfills do not
send this scheduled deadline notification.

For deployment, stage `ops/systemd/astock-daily.timer` and replace the active
`0911-paths.conf` drop-in with the one under `ops/systemd/astock-daily@.service.d/`.
Install the runner, collector, credential loader and mail helper under
`/srv/quanthus/code/releases/<quanthus-commit>/astock-daily/`, then point
`/srv/quanthus/code/current/astock-daily` at that immutable release. Runtime
locks remain under `/srv/quanthus/run/astock-daily/`; per-job retry state
stays with its working data under `/srv/quanthus/work/`.
Populate `/srv/quanthus/config/node/cn01/astock-daily.env` from the example, using
the approved Python environment with PyArrow and pinning the image digest,
source commit and roster SHA-256. Stage `vendor_credentials.py` and
`p10_operational_mail.py` beside the collector. Set the approved Resend
sender and recipients in `astock-daily.env`; the loader reads the Resend key
from the shared secret store only on cutoff failure. The container still uses
`python -m astock.baostock_lane fetch-batch`. A failed batch retains its job
under `/srv/quanthus/work/` for diagnosis.

- A complete, checked job moves to
  `/srv/quanthus/data/daily/releases/<release-id>/` with `package/READY`.
- The sole mutable data selector is
  `/srv/quanthus/data/daily/current/CURRENT.json`. It binds the release
  manifest hash and advances only after an immutable directory is installed.
- The existing CN01-to-OCI-US sync reads `releases/*/package/READY`, assembles
  the existing manifest member format, and preserves its sent-receipt ledger.
  Cut over its source root with the writer. Historical sealed runs stay in
  their original directories.

The dedicated Astock unit does not use the retired Quanthus DWD unit's
`daily.env`. Its Base, News, and legacy pointers are separate. If rolling back
the Astock deployment, restore the prior unit/config and sync source together;
preserve any admitted releases and their last verified selector.

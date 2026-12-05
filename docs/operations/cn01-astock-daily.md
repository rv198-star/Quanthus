# CN01 independent Astock Daily deployment

Work item: [Astock 0.9.11 / #789](../work-items/astock-0911-channel-registry.md).
Use the separate [credential loader](../design/secrets-management.md) for keyed
vendor jobs. The BaoStock Daily path uses the public anonymous session.

The `astock-daily.timer` wakes `astock-daily@scheduled.service` at 21:30
Asia/Shanghai every calendar day. The collector resolves `scheduled` to
today in Shanghai and checks the node's shared A-share Parquet calendar at
`/srv/quanthus/data/source/calendar/ref_trading_calendar.parquet`. A closed
session logs `SKIPPED_NON_TRADING_DAY` and exits successfully before reading the
roster, starting a container, or creating a package, so there is no notification
for that session. Missing, invalid, or conflicting calendar data stops the run
with a calendar error. Keep calendar coverage current. Missed timer events do
not replay at boot; a manual backfill uses `astock-daily@YYYY-MM-DD.service` and
checks that explicit date against the same calendar.

For deployment, stage `ops/systemd/astock-daily.timer` and replace the active
`0911-paths.conf` drop-in with the one under `ops/systemd/astock-daily@.service.d/`.
Install the collector as `/srv/quanthus/run/astock-daily/cn01_astock_daily.py`.
Populate `/srv/quanthus/config/node/cn01/astock-daily.env` from the example, using
the approved Python environment with PyArrow and pinning the image digest,
source commit and roster SHA-256. The container still uses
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

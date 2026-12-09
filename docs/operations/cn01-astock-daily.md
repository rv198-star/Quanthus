# CN01 independent Astock Daily deployment

Work items: [Astock 0.9.11 / #789](../work-items/astock-0911-channel-registry.md) and
[Astock 0.9.12 / #797](https://github.com/rv198-star/Quanthus/issues/797).
Use the separate [credential loader](../design/secrets-management.md) for keyed
vendor jobs. The BaoStock Daily path uses the public anonymous session.

The `astock-daily.timer` wakes `astock-daily@scheduled.service` at 17:35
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
16:28 Asia/Shanghai on the same calendar-day cadence; the TDX package first
became available at 16:19:58 on 2026-12-09, so 16:28 keeps a small margin.
On an open day it uses
the pinned Astock image to download the official TDX package once and stores
the package and its SHA-bound presence receipt under
`/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/<YYYYMMDD>/`.
The receipt classifies each roster symbol as `PRESENT_PRICED`, `PRESENT_ZERO`,
`ABSENT` or `UNKNOWN`. A closed date exits before the image starts and sends no
TDX task mail.

On an open day the scheduled job has one initial round and up to ten retries,
with at least ten minutes (configurable, see below) from the end of one round
to the start of the next. Retries reuse verified sub-batches; `retry.json`
binds the inputs and keeps the same round count across restarts. A conflicting
checkpoint or unconfirmed container stop blocks further automatic dispatch for
that date. At the cutoff (21:00 Asia/Shanghai by default) the collector stops
dispatching, terminates any timed-out batch, and does not publish an
incomplete release. If the retry budget runs out early, the collector waits
until the cutoff to record the failure and request one failure email. The
immutable event and mail receipt are kept separately under
`/srv/quanthus/receipts/cn01-daily-collection/`. Manual dated backfills share
the same retry loop: they use the stable `astock-daily-<date>-manual` working
directory with the identity-bound checkpoint, reuse verified batches across
restarts, amplify TDX-positive 1d rows with the same budget rules, and stop
after the bounded rounds without any wall-clock window. Manual dated backfills do not
send this scheduled deadline notification.

There is one collection path. Successful BaoStock rows are retained across
rounds and only unresolved requests are re-dispatched, whether or not TDX
evidence exists; TDX evidence only changes *how long* rows may retry and
*which empty rows count as final*. Presence evidence is re-read at the start
of every round, so a node that starts before the TDX package lands picks it up
in a later round instead of running the whole job blind. A 1d `EMPTY` or
`FAILED` row with `PRESENT_PRICED` evidence remains eligible through the full
collection window. TDX evidence only ever amplifies retries; it never
suppresses them. EMPTY and FAILED rows of every classification keep the
ordinary budget exactly as the pre-TDX pipeline behaved, so a wrong or
outdated classification can cost extra requests but can never strand a row.

An `EMPTY` row counts as final only when TDX explains it: the security was
`ABSENT` from the market that day or suspended with zero turnover
(`PRESENT_ZERO`). An `EMPTY` row that TDX prices (`PRESENT_PRICED`) or cannot
classify (`UNKNOWN`) means the vendor has not posted the data yet; it blocks
completion and keeps retrying instead of letting the job publish an empty
release. Suspended securities still produce a 1d tradestatus=0 row, so a
legitimate EMPTY only exists for securities missing from the market entirely.
Every unexplained EMPTY - priced, unclassified, or collected without any
evidence - therefore means the vendor has not posted yet; it blocks completion
permanently rather than letting a partial release masquerade as complete.
A TDX outage degrades to retries and a loud cutoff failure instead of
silently publishing empty data.

The collection window, retry spacing and batch container budget are node
configuration, not code constants. `astock-daily.env` may set
`ASTOCK_COLLECTION_START`/`ASTOCK_COLLECTION_CUTOFF` (HH:MM Asia/Shanghai),
`ASTOCK_RETRY_WAIT_SECONDS`, `ASTOCK_BATCH_SIZE`, `ASTOCK_BATCH_MEMORY_MB`,
`ASTOCK_BATCH_CPU_MILLIS`, `ASTOCK_BATCH_TIMEOUT_SECONDS` and
`ASTOCK_TDX_TIMEOUT_SECONDS`; the defaults reproduce CN01 behaviour exactly.
`ASTOCK_BATCH_PACE_SECONDS` (default 0) sets a minimum wall-clock duration per
batch slot: a slow backup node uses a small positive pace so one round's work
spreads across the retry interval instead of bursting through it and idling.
The systemd timer's `OnCalendar` must match `ASTOCK_COLLECTION_START`. Both
nodes share the same 17:35 start because BaoStock publishes the daily rows
around 17:26 (measured 2026-12-09); nodes differ only in cadence - retry
spacing, batch size and pacing - never in an earlier start that would burn
rounds on vendor-side EMPTY. The TDX download deliberately runs outside the
collection lock so the 16:28 timer cannot be starved by a running collection.

The compose drop-ins carry the node identity (QUANTHUS_NODE, HOST_UID, HOST_GID, DOCKER_GID) because the orchestrator container must write data as the host account that owns /srv/quanthus: agentdock 995:995 with docker gid 118 on CN01, ubuntu 1001:1001 with docker gid 108 on oci-1c. Adjust those four lines and the compose file path when installing a new node. Receipt directories, failure-event run ids and mail text derive from QUANTHUS_NODE (default cn01), so each node keeps its own receipts namespace; the release manifest binds the node id, batch size and batch timeout alongside the roster hash. TimeoutStartSec is 12h for the collector (covers the longest configured window plus batch drain; manual backfills have no wall-clock window) and 30min for the TDX download.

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
`python -m astock.baostock_lane fetch-batch`; the 16:28 task uses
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

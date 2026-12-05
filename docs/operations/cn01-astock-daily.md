# CN01 independent Astock Daily deployment

Work item: [Astock 0.9.11 / #789](../work-items/astock-0911-channel-registry.md).
Use the separate [credential loader](../design/secrets-management.md) for keyed
vendor jobs. The BaoStock Daily path uses the public anonymous session.

Pin the Astock image by digest, its exact source revision, and the roster by
SHA-256 before invoking the dated unit. The host entry point is
`python3 -m quanthus.cn01_astock_daily`; the container uses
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

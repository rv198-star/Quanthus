# Runtime version baseline v1

| Field | Decision |
|---|---|
| Status | Adopted target baseline; global rollout deferred |
| Decision date | 2026-12-07 |
| Scope | Quanthus Python services, data tooling, web applications, and the separately released `astock-sources` wheel |
| Canonical Python | CPython 3.12; current acceptance patch 3.12.16 |
| Canonical Node.js | 24.23.0 |
| Transitional Python | CPython 3.10 only for the explicitly frozen paths below; current containers run 3.10.22 |
| Rollout mode | Module-local, opportunistic migration; one final global gap sweep |

## Baseline

- No global runtime upgrade starts while the active product and research programmes remain in
  delivery. Existing module runtime stacks stay frozen; a module may adopt Python 3.12.16 only in
  its own versioned change after its interface and dependency closure pass.
- A genuinely new, independent component may start on Python 3.12.16. New code added to an existing
  frozen module keeps that module's runtime so one executable and test job do not mix interpreters.
- The package continues to parse and run on Python 3.10 until every frozen execution and rebuild
  path has a tested successor. The project metadata therefore remains `>=3.10` during this
  transition.
- Both `web` and `product-web` target Node.js 24.23.0. They migrate independently when web work has
  a natural delivery window; the current Node.js 22 image remains frozen until then.
- Python 3.10 reached end of life on 2026-10-01; Python 3.12 receives security fixes through
  October 2028. This makes 3.12 the conservative shared target already present on OCI-US, while
  avoiding a simultaneous jump to a newer feature line.
- Node.js 24.23.0 is an LTS release. It also satisfies the current `product-web` dependency
  requirement `^22.20 || ^24.12 || >=25`; the current CI pin 22.13.0 does not.
- Node.js 26 runs the current web checks with a `module.register()` deprecation warning. Node.js
  24.23.0 completes the same checks without that warning, so it is the first migration target.
- Dependency versions remain part of the runtime identity. A language version pin without the
  corresponding image digest, wheel hashes, or runtime lock does not reproduce an environment.

## Current distribution

| Surface | Current state | Target |
|---|---|---|
| `.python-version` | `3.10` | `3.12.16` after the remaining frozen-path gates |
| `pyproject.toml` | `requires-python >=3.10`; Ruff and mypy target 3.10 | Transition to `>=3.12,<3.13`, `py312`, and mypy 3.12 |
| GitHub Actions Python | 3.10 and 3.12 | 3.12 only |
| GitHub Actions Node | 22.13.0; only `web` is covered | 24.23.0 for both web applications |
| `web` | `engines.node >=22.13.0` | Exact `24.23.0`; matching Node 24 type definitions |
| `product-web` | No `engines` declaration and no CI job | Exact `24.23.0`; add `npm ci`, build, and tests to CI |
| `ops/platform/Web.Dockerfile` | Three stages use `node:22-bookworm-slim` | One digest-pinned Node 24.23.0 base |
| `ops/data`, `ops/pulse`, `ops/source-watch`, `ops/p6` | Python 3.10 production and rehearsal paths | Versioned Python 3.12 successors |
| `ops/event`, `ops/platform`, `ops/platform/acceptance`, `ops/replay` | Python 3.11 images | Python 3.12 |

The current environment inventory is:

| Environment | Python | Node.js |
|---|---:|---:|
| CN01 | 3.10.12 | 22.17.0 |
| CN02 | 3.10.12; isolated audit environment 3.12.16 | 22.23.3 |
| OCI-US | 3.12.3 | 22.23.1 |
| Mac development host | project environment via uv 3.12.9; system `python3` is 3.9.6 | 25.9.0; project checks use Node 24.23.0 |

CN02 currently has two Quanthus application containers running Python 3.10.22: data cleanup and
the P6 rehearsal replay worker. Hermes was not reachable during this audit, so its live versions
are not included in the table.

## Frozen paths

The following paths remain frozen until their stated exit condition is met:

| Path | Freeze | Exit condition |
|---|---|---|
| `config/pipelines/p10-supplement-sources.v1.json` through `.v4.json` | Exact `astock-sources` 0.1.1 through 0.1.4 wheels, module hashes, and source tranche semantics | Four successor policies pass their consumer tests and production receipts remain readable |
| `dual-lane-dwd-dws.v1` | Python 3.10 runtime contract and accepted artifacts | A separately accepted successor profile and successful readback of retained artifacts |
| Existing Python 3.10 images and containers | Image digests, runtime locks, source revisions, and rollback copies | Replacement images pass cold checks and the rollback window closes |
| Existing Python 3.11 images | Current image digests, dependency resolution, and deployed behavior | Independent Python 3.12 replacements pass their focused checks and the rollback window closes |
| Existing Node.js 22 web images | Image digest and current package lockfiles | The Node.js 24.23.0 image passes cold build/tests and the rollback window closes |
| P6 CN02 rehearsal | Python 3.10 site-packages layout | Rehearsal image rebuilt and verified on Python 3.12 |

Module-local migrations may use the canonical versions. Shared `.python-version`, CI matrices,
package metadata, and common image bases remain at their current values until the final sweep. A
frozen version can receive a correctness or security fix only through its existing versioned image
and policy; such a fix does not create a new Python 3.10, Python 3.11, or Node.js 22 build path.

Freezing a policy or image preserves its evidence. It does not authorize new source collection,
data admission, deployment, or strategy execution.

## Astock compatibility decision

`astock-sources` 0.9.11 remains the canonical released successor library for new and migrated
P10 source work until 0.9.12 is independently audited and published. The unreleased 0.9.12
candidate is the next intended successor because it adds the TDX presence evidence used by
Quanthus issue #797. Its current implementation identity is:

| Item | Value |
|---|---|
| Candidate release | `sources-v0.9.12` (not published yet) |
| Source commit | `73eb5c2e7cfc0547d6e7bda2ccb6cf86721607ed` before independent audit and release publication |
| Candidate wheel SHA256 | `1a62ea0006d70ceb736811061126091cdd54c59ce5d20f34dbb43f028da2c949` from the same source tree; replace with the published release asset hash before adoption |
| Candidate sdist SHA256 | `4bb61f3f1832d94a4d5a188c8cd70acbbeaced777f2980f0bc03aa74a4b99f6a` |
| Python requirement | unchanged: `requires-python >=3.10` |
| Declared source capabilities | 21, unchanged |
| Python module files in the candidate wheel | 38, including 6 private helpers |
| Importable public submodules | 32, up by one through the opt-in `astock.tdx` adapter |

0.9.12 must not be treated as canonical production truth until its final source commit,
published wheel SHA-256, image digests, independent audit, and deployment receipts exist.
Compatibility probes on 2026-12-07 showed the four historical policy declarations resolve
all 21 keys against the 0.9.12 candidate wheel, and the 0.9.12 diff preserves the 0.9.11
public interface while adding `astock.tdx` exports. Post-audit-fix checks on 2026-12-07:
the full Python 3.10 suite passed 454 tests with 5 pre-existing fixed-date failures and
5 skipped (the failures reproduce identically on the 0.9.11 baseline), and the focused
TDX/transport battery passed 15 tests.

The released 0.9.11 identity is:

| Item | Value |
|---|---|
| Release | `sources-v0.9.11` |
| Source commit | `feb855eb98ae18f23eb27e85d4c9409d882f219f` |
| Wheel SHA256 | `ca2d90270dbddcae789b922e1e68cfa0400545b3a149c0b379a8deacbeb05f4d` |
| Python module files in the wheel | 37, including 6 private helpers |
| Importable public submodules | 31, up from 15 in 0.1.4 |
| Declared source capabilities | 21 |

The 0.9.11 package declares `requires-python >=3.10`. Astock development moves to Python 3.12,
while that metadata remains permissive until the frozen Quanthus policies and their Python 3.10
consumers retire.

The compatibility audit found no removed public module, export, function, class, method, or enum
value between 0.1.4 and 0.9.11. It also found no changed default on an existing callable, no new
required parameter, and no new required dataclass field. Of the 17 Python module files in 0.1.4,
13 are byte-identical in 0.9.11. The four changed core files are `__init__.py`, `_parsing.py`,
`contracts.py`, and `transport.py`; their changes add exports or helpers, defaulted retry evidence,
and an opt-in retry policy. The only common-callable shape changes are the defaulted
`RawObservation.attempts` and `retry_history` fields and the defaulted `transport.fetch()`
`retry_policy` argument. `transport.fetch()` still performs one request by default.

Quanthus consumes the root package plus 13 Astock submodules: `a_shares`, `announcements`, `bonds`,
`convertibles`, `disclosures`, `etf_flow`, `funds`, `futures`, `lpr`, `macro`, `news`, `quotes`,
and `rss`. Its P10 contracts also resolve the source requests and parsers for all 21 capabilities.
The Astock release has no Node.js component, so its compatibility boundary is Python-only.

The 21 capabilities consumed by Quanthus v1 through v4 all resolve against 0.9.11:

| Existing policy | Declared capabilities | Resolved on 0.9.11 |
|---|---:|---:|
| `p10-supplement-sources.v1.json` | 15 | 15 |
| `p10-supplement-sources.v2.json` | 3 | 3 |
| `p10-supplement-sources.v3.json` | 1 | 1 |
| `p10-supplement-sources.v4.json` | 2 | 2 |

Migration must create one successor policy per existing tranche. The four policies carry
different response budgets, universes, and qualification scopes. Every successor policy must set
`capability_selection` to `EXACT_DECLARED_SUBSET`; leaving v1 on its historical `ALL_SUPPORTED`
mode would reject the six capabilities declared by v2 through v4.

Validation already completed:

- The four historical wheel environments passed 57 applicable Quanthus tests on Python 3.12.9.
- The four historical declarations resolve all 21 keys against 0.9.11 on Python 3.12.9.
- Astock 0.9.11 core checks pass all 175 tests on Python 3.10.16 and Python 3.12.9.
- Astock 0.9.11's 453-test upstream suite has five failures caused by fixed dates crossing their
  current data windows. The same five failures occur on Python 3.10.16, so they are not a Python
  3.12 regression.

## Runtime validation

The repository-wide comparison used exact commit
`6b48c0ad1651519fd913f9bfa819d904b0d1334c` in an isolated CN02 worktree:

| Runtime | Result | Duration |
|---|---|---:|
| Python 3.12.16 | `9,454 passed, 22 failed, 35 skipped` | 842.34 s |
| Python 3.10.12 | `9,454 passed, 22 failed, 35 skipped` | 893.12 s |

The two `FAILED` lists are identical. Twenty-one failures share the existing planning error
`P10-DATA-SUPPLY-006 has no governing LLD work-item row`; the remaining ODS CLI test fails its
`FREE_SPACE_FLOOR_REACHED` guard. CN02 had approximately 7.5 GB free at the first run and 6.6 GB at
the second. These are repository and host baselines, not Python 3.12 incompatibilities.

The same checkout produced:

- identical Ruff JSON with 278 findings under both environments;
- 1,472 mypy errors in 189 files under both the Python 3.10 and Python 3.12 targets, with only one
  generic-type rendering difference in the diagnostic text; the configured package-mode command
  currently stops before checking because `src/quanthus/py.typed` is absent, so a typing-scope
  decision is still required;
- successful Node.js 24.23.0 `npm ci` for both web applications, `web` lint/build with 18 passing
  tests, and a `product-web` build with 7 passing tests.

The `web` tests invoke the project Python when collecting product state. In a local Node-only shell,
set `QUANTHUS_PYTHON` to the selected project Python so the checks do not fall back to the host's
system interpreter.

## Deferred rollout order

No runtime migration is scheduled now. This sequence is a future checklist for natural module
change windows; it is not a cross-project work package.

1. Keep v1 through v4 policies, their wheels, locks, module hashes, images, and receipts
   immutable and treat the current runtime versions as the freeze state.
2. When a web work window exists, migrate `web` and `product-web` independently to Node.js 24.23.0,
   including matching `@types/node` definitions and module-local CI. Keep the previous image for
   rollback.
3. When P10 source work changes naturally and the chosen Astock successor release is audited,
   add one successor policy per tranche with `EXACT_DECLARED_SUBSET`, switching one tranche at
   a time with the old policy as rollback. Use the audited successor release rather than
   silently assuming either 0.9.11 or 0.9.12.
4. Upgrade the Python 3.11 platform, event, replay, and acceptance images one at a time when their
   owning module is already changing; run focused checks before closing each rollback window.
5. Upgrade data, pulse, source-watch, and P6 Python 3.10 paths as separate versioned successors
   after their frozen consumers have a tested replacement.
6. Perform the global sweep only after the active programmes stabilize and module migrations have
   substantially completed: unify `.python-version`, CI, Ruff, mypy, and then raise
   `requires-python` to `>=3.12,<3.13` before retiring Python 3.10.

The successor-policy change adds one new versioned policy per tranche. Its conflict risk is a
stale wheel or module hash; the verification is exact wheel digest, exact 37-file manifest,
21-key resolution, and consumer tests. The old policies and images are deleted only after their
rollback and evidence-retention conditions expire.

This baseline adds no runtime state or checker. Existing policy files, image pins, package engine
fields, and CI configuration carry the decision. A dedicated drift checker is justified only if
these pins diverge again after migration.

## Verification commands

Run Quanthus checks in the required project Python:

```sh
PYTHON=.venv/bin/python VENV=.venv make check
```

Run Astock compatibility checks in an isolated environment containing the exact wheel:

```sh
PYTHON=/path/to/astock-venv/bin/python make check
```

Run both web applications under the pinned Node.js version:

```sh
(cd web && npm ci && npm run lint && npm test)
(cd product-web && npm ci && npm test)
```

Lifecycle references: [Status of Python versions](https://devguide.python.org/versions/),
[Python 3.12.16](https://www.python.org/downloads/release/python-31216/),
[Node.js 24.23.0](https://nodejs.org/en/blog/release/v24.23.0), and
[Node.js release status](https://nodejs.org/en/about/previous-releases).

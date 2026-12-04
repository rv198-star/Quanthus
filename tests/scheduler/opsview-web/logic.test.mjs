// Node contract tests for the ops view presentation logic.
// Run with: node --experimental-strip-types --test tests/scheduler/opsview-web/*.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const logic = require("../../../web/opsview/opsview-logic.js");
const fixture = JSON.parse(
  readFileSync(new URL("../fixtures/opsview/demo-projection.fixture.json", import.meta.url), "utf8")
);

test("demo fixture exposes documented outcomes through derivation", () => {
  const rows = logic.deriveTaskRows(fixture);
  assert.equal(rows.length, 20);
  const recovery = rows.find((row) => row.task.task_id === "p10.recovery");
  assert.equal(recovery.worstOutcome, "RETRY_WAIT");
  assert.equal(recovery.receiptMissingCount, 1);
  const backfill = rows.find((row) => row.task.task_id === "p10.late_backfill");
  assert.equal(backfill.worstOutcome, "COMPLETE_LATE");
});

test("kpis count obligations not attempts (no double counting on retries)", () => {
  const kpis = logic.computeKpis(fixture);
  const backfill = kpis.find((k) => k.key === "backfill");
  // late_backfill closed COMPLETE_LATE; recovery is RETRY_WAIT but is_backfill=true
  assert.equal(backfill.value, 1);
  const failed = kpis.find((k) => k.key === "failed");
  assert.equal(failed.value, 2); // p10.recovery + p12.daily
  const conflicts = kpis.find((k) => k.key === "conflicts");
  assert.equal(conflicts.value, fixture.conflicts.length);
  const unlinked = kpis.find((k) => k.key === "unlinked");
  assert.equal(unlinked.value, 0);
});

test("chinese labels stay readable for every projected state", () => {
  const states = new Set(fixture.tasks.map((t) => t.state));
  for (const state of states) {
    const label = logic.outcomeLabel(state);
    assert.notEqual(label, state, "missing chinese label for " + state);
  }
  for (const outcome of new Set(fixture.obligations.map((o) => o.business_outcome))) {
    assert.notEqual(logic.outcomeLabel(outcome), outcome, "missing label for " + outcome);
  }
  assert.equal(logic.categoryLabel("A"), "每日正式生产");
  assert.equal(logic.categoryLabel("B"), "失败补全与迟到补数");
  assert.equal(logic.categoryLabel("C"), "常驻守护服务");
  assert.equal(logic.categoryLabel("D"), "人工验收与钻测");
  assert.equal(logic.categoryLabel("E"), "低频构建登记");
  assert.equal(logic.categoryLabel("F"), "研究/预计算");
  assert.equal(logic.categoryLabel("G"), "节点辅助与外部项目");
  for (const task of fixture.tasks) {
    assert.doesNotMatch(logic.categoryLabel(task.category), /^[A-G][ \/]/, "letter leaked for category " + task.category);
  }
});

test("filter by category, state and search text", () => {
  const rows = logic.deriveTaskRows(fixture);
  const bRows = logic.filterTaskRows(rows, { category: "B", state: "ALL", searchQuery: "" });
  assert.deepEqual(bRows.map((r) => r.task.task_id).sort(), ["p10.late_backfill", "p10.recovery"]);
  const searched = logic.filterTaskRows(rows, { category: "ALL", state: "ALL", searchQuery: "补数" });
  assert.equal(searched.length, 1);
  assert.equal(searched[0].task.task_id, "p10.late_backfill");
  const missing = logic.filterTaskRows(rows, { category: "ALL", state: "RECEIPT_MISSING", searchQuery: "" });
  assert.equal(missing.length, 0); // RECEIPT_MISSING is an outcome, not a task state; filter falls back
});

test("timeline geometry covers attempts windows and conflicts", () => {
  const layout = logic.computeTimeline(fixture, fixture.generated_at, 30);
  assert.ok(layout.rows.length >= 10, "expected timeline rows, got " + layout.rows.length);
  const running = layout.rows.filter((r) => r.kind === "running");
  assert.ok(running.length >= 3, "resident services should appear as running bars");
  assert.ok(layout.conflicts.length >= 1);
  for (const row of layout.rows) {
    assert.ok(row.left >= 0 && row.left <= 100);
    assert.ok(row.width > 0);
  }
  assert.match(layout.rangeLabel, /~/);
});

test("failure rows expose cleanup evidence and reason codes", () => {
  const rows = logic.deriveFailureRows(fixture);
  const recovery = rows.find((r) => r.taskId === "p10.recovery");
  assert.equal(recovery.reasonCode, "ATTEMPT_FAILED");
  assert.equal(recovery.cleanupConfirmed, false);
  const p12 = rows.find((r) => r.taskId === "p12.daily");
  assert.equal(p12.failureClass, "BLOCKED_INPUT");
});

test("backfill rows carry epochs and receipt digests", () => {
  const rows = logic.deriveBackfillRows(fixture);
  const late = rows.find((r) => r.obligationId === "p10-late-backfill:2026-12-02");
  assert.equal(late.attemptCount, 2);
  assert.equal(late.businessEpoch, 4);
  assert.equal(late.receipt.receipt_id, "r4-final-receipt");
});

test("evidence chain links task to attempts receipts locks alerts", () => {
  const chain = logic.deriveEvidenceChain(fixture, "p10.late_backfill");
  assert.equal(chain.attempts.length, 2);
  const r4 = chain.attempts.find((a) => a.attempt_id === "p10-late-backfill-20261202-r4");
  assert.equal(r4.receipts[0].receipt_id, "r4-final-receipt");
  assert.equal(r4.locks[0].lock_id, "p10-late-backfill.chain.lock");
  assert.equal(r4.locks[0].state, "released");
  assert.equal(chain.conflicts.length, 0);
  const drill = logic.deriveEvidenceChain(fixture, "p12.smoke_drill");
  assert.equal(drill.conflicts.length, 1);
});

test("asia shanghai rendering of utc instants", () => {
  assert.equal(logic.formatLocal("2026-12-03T21:55:01Z"), "2026-12-04 05:55");
  assert.equal(logic.formatLocal(null), "-");
  assert.equal(logic.formatLocal("garbage"), "garbage");
});


test("user-facing sources contain no letter-prefixed category labels", () => {
  // R2 revision: categories render as chinese task nature names everywhere.
  const sources = [
    "../../../web/opsview/opsview-logic.js",
    "../../../web/opsview/opsview.js",
    "../../../web/opsview/index.html"
  ].map((rel) => [rel, readFileSync(new URL(rel, import.meta.url), "utf8")]);
  for (const [rel, text] of sources) {
    assert.doesNotMatch(text, /[A-G] 硬截止生产/, rel);
    assert.doesNotMatch(text, /[A-G] 恢复/, rel);
    assert.doesNotMatch(text, /[A-G] 常驻/, rel);
    assert.doesNotMatch(text, /[A-G] 手工钻测/, rel);
    assert.doesNotMatch(text, /[A-G] 低频构建/, rel);
    assert.doesNotMatch(text, /[A-G] 研究/, rel);
    assert.doesNotMatch(text, /[A-G] 节点辅助/, rel);
  }
  // every category in the fixture maps to a chinese label without any ascii letter prefix
  for (const letter of ["A", "B", "C", "D", "E", "F", "G"]) {
    assert.doesNotMatch(logic.categoryLabel(letter), /^[A-Z]/, "label must not start with a letter: " + letter);
  }
});

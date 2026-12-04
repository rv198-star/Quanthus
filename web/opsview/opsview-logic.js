/* Pure presentation logic for the read-only ops view page.
 * No DOM access, no fetch, no state mutation helpers here: this module is
 * loaded both by the page and by node-based contract tests.
 */
(function (root) {
  "use strict";

  // Human-facing task nature names. Letters stay stable ids inside the
  // projection and registry; the page never shows them (v1 R2 revision).
  var CATEGORY_LABELS = {
    A: "每日正式生产",
    B: "失败补全与迟到补数",
    C: "常驻守护服务",
    D: "人工验收与钻测",
    E: "低频构建登记",
    F: "研究/预计算",
    G: "节点辅助与外部项目"
  };

  var OUTCOME_LABELS = {
    COMPLETE_ON_TIME: "按时完成",
    COMPLETE_LATE: "迟到完成",
    RETRY_WAIT: "等待重试",
    BLOCKED: "已阻断",
    WAIVED: "经批准豁免",
    RUNNING: "运行中",
    PENDING: "待启动",
    AWAITING_RECEIPT: "等待回执",
    RECEIPT_MISSING: "回执缺失",
    RECONCILIATION_REQUIRED: "需要对账",
    UNVERIFIED: "待核实",
    HEALTHY: "正常",
    DEGRADED: "降级"
  };

  var PLATFORM_LABELS = {
    QUEUED: "排队中",
    SCHEDULED: "已计划",
    PENDING: "待派发",
    RUNNING: "运行中",
    SUCCEEDED: "平台成功",
    FAILED: "平台失败",
    CRASHED: "崩溃",
    CANCELLED: "已取消",
    NONE: "无运行记录"
  };

  var RECEIPT_LABELS = {
    PENDING: "回执等待",
    PRESENT: "回执在场",
    MISSING: "回执缺失",
    INVALID: "回执无效"
  };

  var FRESHNESS_LABELS = {
    FRESH: "新鲜",
    STALE: "偏旧",
    UNVERIFIED: "待核实"
  };

  var CONFLICT_LABELS = {
    window_overlap: "计划重叠",
    waterline: "实际资源越限",
    mutex: "锁争用"
  };

  var STATE_BADGE = {
    COMPLETE_ON_TIME: "st-ok",
    COMPLETE_LATE: "st-warn",
    WAIVED: "st-gray",
    RUNNING: "st-run",
    HEALTHY: "st-ok",
    DEGRADED: "st-warn",
    PENDING: "st-gray",
    AWAITING_RECEIPT: "st-run",
    RETRY_WAIT: "st-warn",
    BLOCKED: "st-purple",
    RECEIPT_MISSING: "st-err",
    RECONCILIATION_REQUIRED: "st-purple",
    UNVERIFIED: "st-purple",
    FAILED: "st-err",
    CRASHED: "st-err",
    CANCELLED: "st-gray",
    SUCCEEDED: "st-ok",
    NONE: "st-gray",
    PRESENT: "st-ok",
    MISSING: "st-err",
    INVALID: "st-purple"
  };

  function outcomeLabel(value) { return OUTCOME_LABELS[value] || PLATFORM_LABELS[value] || RECEIPT_LABELS[value] || value || "未知"; }
  function categoryLabel(value) { return CATEGORY_LABELS[value] || value || "未分类"; }
  function freshnessLabel(value) { return FRESHNESS_LABELS[value] || value || "未知"; }
  function conflictLabel(value) { return CONFLICT_LABELS[value] || value || "未知冲突"; }
  function badgeClass(value) { return STATE_BADGE[value] || "st-gray"; }

  function pad2(n) { return String(n).padStart(2, "0"); }

  function formatLocal(iso) {
    if (!iso) return "-";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    // Asia/Shanghai business timezone: the registry records UTC and the
    // page renders the business cutover timezone.
    var shifted = new Date(d.getTime() + 8 * 3600 * 1000);
    return shifted.getUTCFullYear() + "-" + pad2(shifted.getUTCMonth() + 1) + "-" + pad2(shifted.getUTCDate())
      + " " + pad2(shifted.getUTCHours()) + ":" + pad2(shifted.getUTCMinutes());
  }

  function shortSha(sha) {
    if (!sha) return "-";
    return sha.length > 16 ? sha.slice(0, 12) + "…" : sha;
  }

  function ageSeconds(fromIso, toIso) {
    var a = new Date(fromIso).getTime();
    var b = new Date(toIso).getTime();
    if (isNaN(a) || isNaN(b)) return null;
    return Math.max(0, Math.round((b - a) / 1000));
  }

  function humanAge(sec) {
    if (sec === null || sec === undefined) return "未知";
    if (sec < 90) return sec + " 秒";
    if (sec < 5400) return Math.round(sec / 60) + " 分钟";
    return (sec / 3600).toFixed(1) + " 小时";
  }

  /* Derive the rows the today-tab table needs from the projection. */
  function deriveTaskRows(projection) {
    var obligationsByTask = {};
    (projection.obligations || []).forEach(function (o) {
      (obligationsByTask[o.task_id] = obligationsByTask[o.task_id] || []).push(o);
    });
    return (projection.tasks || []).map(function (t) {
      var obs = obligationsByTask[t.task_id] || [];
      var open = obs.filter(function (o) {
        return ["COMPLETE_ON_TIME", "COMPLETE_LATE", "WAIVED"].indexOf(o.business_outcome) === -1;
      });
      var receiptMissing = obs.filter(function (o) { return o.receipt_status === "MISSING"; }).length;
      var reconciliation = obs.filter(function (o) { return o.business_outcome === "RECONCILIATION_REQUIRED"; }).length;
      return {
        task: t,
        obligations: obs,
        openCount: open.length,
        receiptMissingCount: receiptMissing,
        reconciliationCount: reconciliation,
        worstOutcome: open.length ? open[0].business_outcome : (obs.length ? obs[0].business_outcome : null)
      };
    });
  }

  function filterTaskRows(rows, filters) {
    var query = (filters.searchQuery || "").trim().toLowerCase();
    return rows.filter(function (row) {
      var t = row.task;
      if (filters.category && filters.category !== "ALL" && t.category !== filters.category) return false;
      if (filters.state && filters.state !== "ALL" && t.state !== filters.state
        && row.obligations.every(function (o) { return o.business_outcome !== filters.state; })) return false;
      if (!query) return true;
      var haystack = [t.task_id, t.display_name, t.node, t.authority.execution_authority,
        t.authority.business_receipt_owner, t.authority.trigger_source].join(" ").toLowerCase();
      return haystack.indexOf(query) !== -1;
    });
  }

  /* KPI strip: pending, running, failed/repeatedly failing, backfill backlog,
   * conflicts, worst source freshness. Counts come from the projection only. */
  function computeKpis(projection) {
    var obs = projection.obligations || [];
    var tasks = projection.tasks || [];
    var runningTasks = tasks.filter(function (t) { return t.state === "RUNNING"; }).length;
    var pending = obs.filter(function (o) { return o.business_outcome === "PENDING"; }).length;
    var failed = obs.filter(function (o) {
      return ["RETRY_WAIT", "BLOCKED"].indexOf(o.business_outcome) !== -1;
    }).length;
    var receiptMissing = obs.filter(function (o) { return o.business_outcome === "RECEIPT_MISSING"; }).length;
    var backfillOpen = obs.filter(function (o) {
      return (o.is_backfill || o.is_rerun) && ["COMPLETE_ON_TIME", "COMPLETE_LATE", "WAIVED"].indexOf(o.business_outcome) === -1;
    }).length;
    var conflicts = (projection.conflicts || []).length;
    var unlinked = (projection.unlinked || []).length;
    var reconciliation = obs.filter(function (o) { return o.business_outcome === "RECONCILIATION_REQUIRED"; }).length;
    return [
      { key: "running", label: "在跑任务", value: runningTasks, tone: "run",
        detail: "含常驻服务连续性观察" },
      { key: "pending", label: "待跑义务", value: pending, tone: "gray",
        detail: "未到触发或等待上一轮" },
      { key: "failed", label: "未闭环失败/阻断", value: failed, tone: failed ? "err" : "ok",
        detail: "RETRY_WAIT + BLOCKED" },
      { key: "receipt", label: "回执缺失", value: receiptMissing, tone: receiptMissing ? "err" : "ok",
        detail: "平台终态后无合法业务回执" },
      { key: "backfill", label: "补数积压", value: backfillOpen, tone: backfillOpen ? "warn" : "ok",
        detail: "未闭环的补跑/重跑义务" },
      { key: "conflicts", label: "资源与计划冲突", value: conflicts, tone: conflicts ? "warn" : "ok",
        detail: "窗口重叠 / 水位越限 / 锁争用" },
      { key: "reconciliation", label: "需要对账", value: reconciliation, tone: reconciliation ? "purple" : "ok",
        detail: "身份摘要不一致" },
      { key: "unlinked", label: "未关联证据", value: unlinked, tone: unlinked ? "purple" : "ok",
        detail: "无法按稳定身份链接，未猜测归属" }
    ];
  }

  /* Timeline layout: project every window/attempt onto a percent axis
   * spanning [now - windowH, now + windowH]. Outputs geometry only. */
  function computeTimeline(projection, referenceIso, windowHours) {
    var center = new Date(referenceIso).getTime();
    if (isNaN(center)) return { rows: [], rangeLabel: "-", nowPct: 50 };
    var spanMs = windowHours * 3600 * 1000;
    var startMs = center - spanMs;
    var endMs = center + spanMs;
    function pct(ms) { return Math.max(0, Math.min(100, ((ms - startMs) / (endMs - startMs)) * 100)); }
    var rows = [];
    var tasksById = {};
    (projection.tasks || []).forEach(function (t) { tasksById[t.task_id] = t; });
    (projection.schedule && projection.schedule.windows || []).forEach(function (w) {
      var s = new Date(w.start).getTime();
      var e = new Date(w.end).getTime();
      if (isNaN(s) || isNaN(e) || e < startMs || s > endMs) return;
      rows.push({
        kind: w.kind === "protected" ? "protected" : (w.origin === "lease" ? "lease" : "scheduled"),
        taskId: w.task_id,
        label: (tasksById[w.task_id] || {}).display_name || w.task_id || w.kind,
        left: pct(s),
        width: Math.max(0.4, pct(e) - pct(s)),
        title: w.kind + " " + formatLocal(w.start) + " ~ " + formatLocal(w.end),
        node: w.node
      });
    });
    (projection.attempts || []).forEach(function (a) {
      if (!a.started_at) return;
      var s = new Date(a.started_at).getTime();
      var e = a.ended_at ? new Date(a.ended_at).getTime() : center;
      if (isNaN(s) || e < startMs || s > endMs) return;
      rows.push({
        kind: a.platform_status === "RUNNING" ? "running" : (a.platform_status === "SUCCEEDED" ? "ok" : "failed"),
        taskId: a.task_id,
        attemptId: a.attempt_id,
        label: (tasksById[a.task_id] || {}).display_name || a.task_id,
        left: pct(s),
        width: Math.max(0.4, pct(e) - pct(s)),
        title: a.attempt_id + " " + a.platform_status,
        node: a.node
      });
    });
    var conflicts = (projection.conflicts || []).map(function (c) {
      var s = c.window_start ? new Date(c.window_start).getTime() : NaN;
      var e = c.window_end ? new Date(c.window_end).getTime() : (isNaN(s) ? NaN : s + 1800 * 1000);
      return {
        type: c.conflict_type,
        tasks: c.tasks,
        left: isNaN(s) ? 0 : pct(s),
        width: isNaN(s) ? 0 : Math.max(0.5, pct(e) - pct(s)),
        detail: c.detail
      };
    });
    return {
      rows: rows,
      conflicts: conflicts,
      nowPct: pct(center),
      rangeLabel: formatLocal(new Date(startMs).toISOString()) + " ~ " + formatLocal(new Date(endMs).toISOString())
    };
  }

  /* Failures tab rows: open failures, repeated failures, blocked items. */
  function deriveFailureRows(projection) {
    var tasksById = {};
    (projection.tasks || []).forEach(function (t) { tasksById[t.task_id] = t; });
    var rows = [];
    (projection.obligations || []).forEach(function (o) {
      if (["RETRY_WAIT", "BLOCKED", "RECEIPT_MISSING", "RECONCILIATION_REQUIRED"].indexOf(o.business_outcome) === -1) return;
      var t = tasksById[o.task_id] || {};
      var attempts = (projection.attempts || []).filter(function (a) { return o.attempt_ids.indexOf(a.attempt_id) !== -1; });
      var failCount = attempts.filter(function (a) { return a.platform_status === "FAILED" || a.platform_status === "CRASHED"; }).length;
      var latest = attempts.slice().sort(function (x, y) {
        return String(y.ended_at || "").localeCompare(String(x.ended_at || ""));
      })[0];
      rows.push({
        taskId: o.task_id,
        obligationId: o.obligation_id,
        displayName: t.display_name || o.task_id,
        category: t.category,
        outcome: o.business_outcome,
        platform: o.platform_status,
        receiptStatus: o.receipt_status,
        reasonCode: o.reason_code,
        failureClass: latest ? latest.failure_class : null,
        failCount: Math.max(failCount, t.recent_failure_count || 0),
        owner: (t.authority || {}).business_receipt_owner || "-",
        note: latest ? latest.note : null,
        cleanupConfirmed: latest ? latest.cleanup_confirmed : null
      });
    });
    return rows;
  }

  /* Backfill tab rows: every obligation marked backfill/rerun plus open ones. */
  function deriveBackfillRows(projection) {
    var tasksById = {};
    (projection.tasks || []).forEach(function (t) { tasksById[t.task_id] = t; });
    return (projection.obligations || []).filter(function (o) {
      return o.is_backfill || o.is_rerun || o.business_outcome === "COMPLETE_LATE";
    }).map(function (o) {
      var t = tasksById[o.task_id] || {};
      return {
        taskId: o.task_id,
        obligationId: o.obligation_id,
        displayName: t.display_name || o.task_id,
        outcome: o.business_outcome,
        platform: o.platform_status,
        receiptStatus: o.receipt_status,
        attempts: o.attempt_ids,
        attemptCount: o.attempt_ids.length,
        businessEpoch: o.business_admission_epoch,
        receipt: o.receipt,
        deadline: o.completion_deadline_at,
        isBackfill: o.is_backfill,
        isRerun: o.is_rerun,
        owner: (t.authority || {}).business_receipt_owner || "-"
      };
    });
  }

  /* Evidence chain for the drawer: task -> obligations -> attempts ->
   * receipts, locks, alerts, resources, intents. */
  function deriveEvidenceChain(projection, taskId) {
    var task = null;
    (projection.tasks || []).forEach(function (t) { if (t.task_id === taskId) task = t; });
    if (!task) return null;
    var obligations = (projection.obligations || []).filter(function (o) { return o.task_id === taskId; });
    var attempts = (projection.attempts || []).filter(function (a) { return a.task_id === taskId; });
    var conflicts = (projection.conflicts || []).filter(function (c) { return c.tasks.indexOf(taskId) !== -1; });
    var nodeRows = (projection.nodes || []).filter(function (n) { return n.node === task.node; });
    return { task: task, obligations: obligations, attempts: attempts, conflicts: conflicts, nodes: nodeRows,
      unlinked: (projection.unlinked || []).filter(function (u) { return u.task_id === taskId; }) };
  }

  var api = {
    outcomeLabel: outcomeLabel,
    categoryLabel: categoryLabel,
    freshnessLabel: freshnessLabel,
    conflictLabel: conflictLabel,
    badgeClass: badgeClass,
    formatLocal: formatLocal,
    shortSha: shortSha,
    ageSeconds: ageSeconds,
    humanAge: humanAge,
    deriveTaskRows: deriveTaskRows,
    filterTaskRows: filterTaskRows,
    computeKpis: computeKpis,
    computeTimeline: computeTimeline,
    deriveFailureRows: deriveFailureRows,
    deriveBackfillRows: deriveBackfillRows,
    deriveEvidenceChain: deriveEvidenceChain,
    CATEGORY_LABELS: CATEGORY_LABELS,
    OUTCOME_LABELS: OUTCOME_LABELS
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.OpsViewLogic = api;
  }
})(typeof window !== "undefined" ? window : globalThis);

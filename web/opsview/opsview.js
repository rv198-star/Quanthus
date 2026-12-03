/* Browser rendering layer for the read-only ops view.
 * Data comes only from the read-only HTTP API (or the embedded fixture
 * projection for offline review). This script contains no write, trigger,
 * rerun, pause or tuning control: buttons are evidence links only, and the
 * control seam renders authority + prerequisites as text.
 */
(function () {
  "use strict";

  var L = window.OpsViewLogic;

  var state = {
    projection: null,
    sourceMode: "loading",
    activeTab: "today",
    categoryFilter: "ALL",
    statusFilter: "ALL",
    searchQuery: "",
    conflictTypeFilter: "ALL",
    conflictNodeFilter: "ALL",
    selectedTaskId: null,
    autoRefresh: true,
    lastError: null
  };

  function $(id) { return document.getElementById(id); }

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/\x27/g, "&#39;");
  }

  function badge(value, extra) {
    return '<span class="badge ' + L.badgeClass(value) + (extra ? " " + extra : "") + '">'
      + escapeHtml(L.outcomeLabel(value)) + "</span>";
  }

  /* ---- data loading -------------------------------------------------- */

  function loadProjection() {
    return fetch("/ops/v1/projection", { cache: "no-store" }).then(function (resp) {
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      return resp.json();
    }).then(function (doc) {
      state.projection = doc;
      state.sourceMode = doc.projection_mode === "fixture" ? "fixture-api" : "api";
      state.lastError = null;
      return doc;
    }).catch(function (err) {
      if (window.OPSVIEW_FIXTURE) {
        state.projection = window.OPSVIEW_FIXTURE;
        state.sourceMode = "fixture-embedded";
        state.lastError = null;
        return window.OPSVIEW_FIXTURE;
      }
      state.lastError = String(err && err.message ? err.message : err);
      throw err;
    });
  }

  function sourceModeText() {
    if (state.sourceMode === "api") return "实时只读采集投影";
    if (state.sourceMode === "fixture-api") return "演示投影（fixture 数据经只读 API 提供，非实时采集）";
    if (state.sourceMode === "fixture-embedded") return "演示投影（内嵌 fixture，未连接任何采集源）";
    return "加载中";
  }

  /* ---- top bar -------------------------------------------------------- */

  function renderTopbar() {
    var doc = state.projection;
    if (!doc) return;
    $("lastCollected").textContent = L.formatLocal(doc.generated_at) + "（投影生成）";
    var worst = doc.freshness ? doc.freshness.worst : "UNVERIFIED";
    var worstSource = null;
    (doc.freshness.sources || []).forEach(function (s) {
      if (s.freshness === worst && !worstSource) worstSource = s;
    });
    var lag = worstSource ? L.humanAge(worstSource.freshness_lag_sec) + "前" : "-";
    $("freshnessText").textContent = L.freshnessLabel(worst) + " · 最慢源 " + lag;
    var pill = $("freshnessPill");
    pill.className = "pill";
    if (worst === "UNVERIFIED") pill.classList.add("pill-degraded");
    else if (worst === "STALE") pill.classList.add("pill-stale");
    $("sourceModeText").textContent = sourceModeText();
  }

  /* ---- KPI strip ------------------------------------------------------ */

  var KPI_TONE_CLASS = { ok: "kpi-ok", run: "kpi-run", warn: "kpi-warn", err: "kpi-err", purple: "kpi-purple", gray: "kpi-gray" };

  function renderKpis() {
    var grid = $("kpiGrid");
    var kpis = L.computeKpis(state.projection);
    grid.innerHTML = kpis.map(function (kpi) {
      return '<div class="kpi-card ' + (KPI_TONE_CLASS[kpi.tone] || "kpi-gray") + '">'
        + '<div class="kpi-label">' + escapeHtml(kpi.label) + "</div>"
        + '<div class="kpi-value">' + kpi.value + "</div>"
        + '<div class="kpi-detail">' + escapeHtml(kpi.detail) + "</div>"
        + "</div>";
    }).join("");
  }

  /* ---- shared helpers -------------------------------------------------- */

  function catClass(category) {
    var map = { A: "cat-daily", B: "cat-backfill", C: "cat-service", D: "cat-owner",
      E: "cat-build", F: "cat-kernel", G: "cat-gray" };
    return map[category] || "cat-gray";
  }

  function catBadge(category) {
    return '<span class="badge ' + catClass(category) + '">' + escapeHtml(L.categoryLabel(category)) + "</span>";
  }

  function latestAttemptFor(taskId) {
    var best = null;
    (state.projection.attempts || []).forEach(function (a) {
      if (a.task_id !== taskId) return;
      if (!best || String(a.ended_at || a.started_at || "") > String(best.ended_at || best.started_at || "")) best = a;
    });
    return best;
  }

  /* ---- today tab -------------------------------------------------------- */

  function renderTodayTab(container) {
    var rows = L.filterTaskRows(L.deriveTaskRows(state.projection), {
      category: state.categoryFilter, state: state.statusFilter, searchQuery: state.searchQuery
    });
    var categories = ["ALL", "A", "B", "C", "D", "E", "F", "G"];
    var statuses = ["ALL", "RUNNING", "PENDING", "COMPLETE_ON_TIME", "COMPLETE_LATE", "RETRY_WAIT",
      "BLOCKED", "RECEIPT_MISSING", "AWAITING_RECEIPT", "RECONCILIATION_REQUIRED", "UNVERIFIED"];
    var html = "";
    html += '<div class="toolbar">';
    html += '<div class="filter-group" id="catFilters">' + categories.map(function (c) {
      var label = c === "ALL" ? "全部任务" : L.categoryLabel(c);
      return '<button type="button" class="chip ' + (state.categoryFilter === c ? "active" : "") + '" data-cat="' + c + '">' + escapeHtml(label) + "</button>";
    }).join("") + "</div>";
    html += '<div class="filter-group">';
    html += '<select id="statusFilterSelect" class="ctrl-select" aria-label="按状态筛选">' + statuses.map(function (s) {
      var label = s === "ALL" ? "全部状态" : L.outcomeLabel(s);
      return '<option value="' + s + '" ' + (state.statusFilter === s ? "selected" : "") + ">" + escapeHtml(label) + "</option>";
    }).join("") + "</select>";
    html += '<input type="search" id="taskSearchInput" class="ctrl-input search-input" placeholder="搜索任务名 / 编号 / 负责人 / 执行面" value="' + escapeHtml(state.searchQuery) + '">';
    html += "</div></div>";

    html += '<div class="table-wrap"><table><thead><tr>';
    ["任务名", "性质", "触发源", "执行权威", "平台状态", "业务结果", "回执", "最近运行", "未闭环", "负责人", "证据"].forEach(function (h) {
      html += "<th>" + h + "</th>";
    });
    html += "</tr></thead><tbody>";
    if (!rows.length) {
      html += '<tr><td colspan="11" class="empty-state">没有匹配当前筛选条件的任务。投影照常，仅筛选无结果。</td></tr>';
    }
    rows.forEach(function (row) {
      var t = row.task;
      var latest = latestAttemptFor(t.task_id);
      var platform = latest ? latest.platform_status : (t.state === "UNVERIFIED" ? "NONE" : t.state);
      var outcome = row.worstOutcome || (t.identity_shape === "business_obligation" ? "PENDING" : t.state);
      var receiptStatus = null;
      row.obligations.forEach(function (o) {
        if (!receiptStatus || o.receipt_status === "MISSING" || o.receipt_status === "INVALID") receiptStatus = o.receipt_status;
      });
      html += '<tr class="clickable-row" data-task-id="' + escapeHtml(t.task_id) + '">';
      html += '<td><div class="task-name-cell"><span>' + escapeHtml(t.display_name) + "</span>"
        + '<span class="task-sub mono">' + escapeHtml(t.task_id) + " · " + escapeHtml(t.node) + "</span></div></td>";
      html += "<td>" + catBadge(t.category) + "</td>";
      html += "<td>" + escapeHtml(t.authority.trigger_source) + "</td>";
      html += "<td>" + escapeHtml(t.authority.execution_authority) + "</td>";
      html += "<td>" + badge(platform) + "</td>";
      html += "<td>" + badge(outcome) + "</td>";
      html += "<td>" + (receiptStatus ? badge(receiptStatus) : '<span class="task-sub">不适用</span>') + "</td>";
      html += '<td class="mono" style="color:var(--text-secondary);">' + escapeHtml(latest ? L.formatLocal(latest.ended_at || latest.started_at) : "-") + "</td>";
      var openText = row.openCount ? String(row.openCount) : "0";
      html += '<td class="mono" style="color:' + (row.openCount ? "#fca5a5" : "var(--text-muted)") + '">' + openText + "</td>";
      html += "<td>" + escapeHtml(t.authority.business_receipt_owner) + "</td>";
      html += '<td><button type="button" class="btn btn-sm btn-evidence" data-evidence-id="' + escapeHtml(t.task_id) + '">查看证据</button></td>';
      html += "</tr>";
    });
    html += "</tbody></table></div>";
    container.innerHTML = html;

    container.querySelectorAll("#catFilters .chip").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.categoryFilter = btn.dataset.cat;
        renderActiveTab();
      });
    });
    container.querySelector("#statusFilterSelect").addEventListener("change", function (e) {
      state.statusFilter = e.target.value;
      renderActiveTab();
    });
    container.querySelector("#taskSearchInput").addEventListener("input", function (e) {
      state.searchQuery = e.target.value;
      renderActiveTab();
    });
    bindRowClicks(container);
  }

  /* ---- timeline tab ----------------------------------------------------- */

  var TL_BAR_CLASS = {
    running: "tl-bar-run", ok: "tl-bar-ok", failed: "tl-bar-err",
    protected: "tl-bar-gray", lease: "tl-bar-manual", scheduled: "tl-bar-warn"
  };

  function renderTimelineTab(container) {
    var layout = L.computeTimeline(state.projection, state.projection.generated_at, 30);
    var html = "";
    html += '<div class="timeline-header-bar"><div class="timeline-legend">';
    html += '<span class="tl-leg-item"><span class="tl-swatch" style="background:#38bdf8;"></span>在跑执行</span>';
    html += '<span class="tl-leg-item"><span class="tl-swatch" style="background:#22c55e;"></span>完成执行</span>';
    html += '<span class="tl-leg-item"><span class="tl-swatch" style="background:#ef4444;"></span>失败执行</span>';
    html += '<span class="tl-leg-item"><span class="tl-swatch" style="background:#94a3b8;"></span>保护窗（登记）</span>';
    html += '<span class="tl-leg-item"><span class="tl-swatch" style="background:#c084fc;"></span>D/E lease 窗口</span>';
    html += "</div>";
    html += '<span class="demo-micro">窗口：' + escapeHtml(layout.rangeLabel) + " · 点击任意时间条打开证据链</span></div>";

    html += '<div class="timeline-shell"><div class="timeline-inner">';
    html += '<div class="tl-axis"><div class="tl-axis-label">任务与时间条</div>';
    html += '<div class="tl-axis-ticks"><div class="tl-now-badge" style="left:' + layout.nowPct + '%">投影时点</div></div></div>';

    var rowsByKey = {};
    layout.rows.forEach(function (row) {
      var key = (row.node || "?") + "|" + (row.taskId || row.label);
      (rowsByKey[key] = rowsByKey[key] || { label: row.label, node: row.node, taskId: row.taskId, bars: [] }).bars.push(row);
    });
    var keys = Object.keys(rowsByKey).sort();
    if (!keys.length) {
      html += '<div class="empty-state">窗口内没有计划或执行时间条</div>';
    }
    keys.forEach(function (key) {
      var row = rowsByKey[key];
      html += '<div class="tl-row"><div class="tl-row-meta"><div class="tl-row-title">' + escapeHtml(row.label) + "</div>";
      html += '<div class="tl-row-sub mono">' + escapeHtml(row.node || "-") + "</div></div>";
      html += '<div class="tl-track"><div class="tl-now-line" style="left:' + layout.nowPct + '%"></div>';
      layout.conflicts.forEach(function (c) {
        if (!row.taskId || c.tasks.indexOf(row.taskId) === -1) return;
        var bandClass = c.type === "mutex" ? "lock" : (c.type === "waterline" ? "resource" : "overlap");
        html += '<div class="tl-conflict-band ' + bandClass + '" style="left:' + c.left + '%;width:' + c.width + '%" title="' + escapeHtml(c.detail) + '"></div>';
      });
      row.bars.forEach(function (bar) {
        html += '<div class="tl-bar ' + (TL_BAR_CLASS[bar.kind] || "tl-bar-gray") + '" style="left:' + bar.left + '%;width:' + bar.width + '%"'
          + (bar.taskId ? ' data-task-id="' + escapeHtml(bar.taskId) + '"' : "") + ' title="' + escapeHtml(bar.title) + '">'
          + "<span>" + escapeHtml(bar.label) + "</span></div>";
      });
      html += "</div></div>";
    });
    html += "</div></div>";
    container.innerHTML = html;
    container.querySelectorAll(".tl-bar[data-task-id]").forEach(function (bar) {
      bar.addEventListener("click", function () { openDrawer(bar.dataset.taskId); });
    });
  }

  /* ---- failures tab ----------------------------------------------------- */

  function renderFailuresTab(container) {
    var rows = L.deriveFailureRows(state.projection);
    var html = '<div class="toolbar"><div style="font-size:12.5px;color:var(--text-secondary);">'
      + "未闭环失败、阻断、回执缺失与对账项（共 <strong>" + rows.length + "</strong> 项）</div></div>";
    html += '<div class="table-wrap"><table><thead><tr>';
    ["任务与义务", "平台/业务/回执", "原因码", "失败类别", "清场确认", "负责人", "证据"].forEach(function (h) { html += "<th>" + h + "</th>"; });
    html += "</tr></thead><tbody>";
    if (!rows.length) html += '<tr><td colspan="7" class="empty-state">当前没有未闭环失败项</td></tr>';
    rows.forEach(function (row) {
      html += '<tr class="clickable-row" data-task-id="' + escapeHtml(row.taskId) + '">';
      html += '<td><div class="task-name-cell"><span>' + escapeHtml(row.displayName) + "</span>"
        + '<span class="task-sub mono">' + escapeHtml(row.obligationId) + "</span></div></td>";
      html += "<td>" + badge(row.platform) + " " + badge(row.outcome) + " " + badge(row.receiptStatus) + "</td>";
      html += '<td class="mono">' + escapeHtml(row.reasonCode || "-") + "</td>";
      html += "<td>" + escapeHtml(row.failureClass || "-") + "</td>";
      var cleanup = row.cleanupConfirmed === true ? "已确认" : (row.cleanupConfirmed === false ? '<span style="color:#fca5a5;">未确认</span>' : "未知");
      html += "<td>" + cleanup + "</td>";
      html += "<td>" + escapeHtml(row.owner) + "</td>";
      html += '<td><button type="button" class="btn btn-sm btn-evidence" data-evidence-id="' + escapeHtml(row.taskId) + '">查看证据</button></td>';
      html += "</tr>";
    });
    html += "</tbody></table></div>";
    container.innerHTML = html;
    bindRowClicks(container);
  }

  /* ---- backfill tab ----------------------------------------------------- */

  function renderBackfillTab(container) {
    var rows = L.deriveBackfillRows(state.projection);
    var html = '<div class="toolbar"><div style="font-size:12.5px;color:var(--text-secondary);">'
      + "补数与重跑义务（共 <strong>" + rows.length + "</strong> 项；同一义务多次尝试只计一行）</div></div>";
    html += '<div class="table-wrap"><table><thead><tr>';
    ["业务义务", "任务", "业务结果", "回执", "尝试次数", "业务代际", "回执摘要", "截止", "负责人", "证据"].forEach(function (h) { html += "<th>" + h + "</th>"; });
    html += "</tr></thead><tbody>";
    if (!rows.length) html += '<tr><td colspan="10" class="empty-state">当前没有补数或重跑义务</td></tr>';
    rows.forEach(function (row) {
      html += '<tr class="clickable-row" data-task-id="' + escapeHtml(row.taskId) + '">';
      html += '<td class="mono">' + escapeHtml(row.obligationId) + "</td>";
      html += "<td>" + escapeHtml(row.displayName) + "</td>";
      html += "<td>" + badge(row.outcome) + "</td>";
      html += "<td>" + badge(row.receiptStatus) + "</td>";
      html += '<td class="mono">' + row.attemptCount + "</td>";
      html += '<td class="mono">' + (row.businessEpoch === null || row.businessEpoch === undefined ? "-" : row.businessEpoch) + "</td>";
      html += '<td class="mono" title="' + escapeHtml(row.receipt && row.receipt.output_sha256 || "") + '">'
        + escapeHtml(row.receipt ? L.shortSha(row.receipt.output_sha256) : "-") + "</td>";
      html += '<td class="mono">' + escapeHtml(row.deadline ? L.formatLocal(row.deadline) : "-") + "</td>";
      html += "<td>" + escapeHtml(row.owner) + "</td>";
      html += '<td><button type="button" class="btn btn-sm btn-evidence" data-evidence-id="' + escapeHtml(row.taskId) + '">查看证据</button></td>';
      html += "</tr>";
    });
    html += "</tbody></table></div>";
    container.innerHTML = html;
    bindRowClicks(container);
  }

  /* ---- resources & conflicts tab ---------------------------------------- */

  function formatBytes(value) {
    if (value === null || value === undefined) return "-";
    var gib = value / (1024 * 1024 * 1024);
    if (gib >= 1) return gib.toFixed(1) + " GiB";
    return (value / (1024 * 1024)).toFixed(0) + " MiB";
  }

  function meterRow(label, pct, unit) {
    var shown = pct === null || pct === undefined ? "-" : pct + unit;
    var width = pct === null || pct === undefined ? 0 : Math.min(100, pct);
    var color = pct === null || pct === undefined ? "var(--text-muted)" : (pct >= 85 ? "#ef4444" : (pct >= 65 ? "#f59e0b" : "#38bdf8"));
    return '<div class="meter-row"><div class="meter-top"><span>' + label + '</span><span class="mono">' + shown + "</span></div>"
      + '<div class="meter-track"><div class="meter-fill" style="width:' + width + '%;background:' + color + ';"></div></div></div>';
  }

  function renderResourcesTab(container) {
    var doc = state.projection;
    var conflicts = (doc.conflicts || []).filter(function (c) {
      if (state.conflictTypeFilter !== "ALL" && c.conflict_type !== state.conflictTypeFilter) return false;
      if (state.conflictNodeFilter !== "ALL" && c.node !== state.conflictNodeFilter) return false;
      return true;
    });
    var nodes = doc.nodes || [];
    var html = '<div class="toolbar">';
    html += '<div class="filter-group">';
    var types = [["ALL", "全部冲突类型"], ["window_overlap", "计划重叠"], ["waterline", "实际资源越限"], ["mutex", "锁争用"]];
    html += '<select id="conflictTypeSelect" class="ctrl-select">' + types.map(function (pair) {
      return '<option value="' + pair[0] + '" ' + (state.conflictTypeFilter === pair[0] ? "selected" : "") + ">" + pair[1] + "</option>";
    }).join("") + "</select>";
    var nodeNames = ["ALL"].concat(nodes.map(function (n) { return n.node; }));
    html += '<select id="conflictNodeSelect" class="ctrl-select">' + nodeNames.map(function (n) {
      return '<option value="' + n + '" ' + (state.conflictNodeFilter === n ? "selected" : "") + ">" + (n === "ALL" ? "全部节点" : n) + "</option>";
    }).join("") + "</select>";
    html += "</div></div>";

    html += '<div class="node-grid">';
    nodes.forEach(function (node) {
      var snap = node.latest_snapshot;
      html += '<div class="node-card">';
      html += '<div class="node-head"><span class="node-title">' + escapeHtml(node.node) + "</span>";
      html += '<span class="task-sub mono">' + (snap ? escapeHtml(L.formatLocal(snap.observed_at)) : "无快照") + "</span></div>";
      if (snap) {
        var memPct = snap.mem_total_bytes ? Math.round(100 * (1 - snap.mem_available_bytes / snap.mem_total_bytes)) : null;
        html += '<div class="meter-list">';
        html += meterRow("CPU", snap.cpu_utilization !== null && snap.cpu_utilization !== undefined ? Math.round(snap.cpu_utilization * 100) : null, "%");
        html += meterRow("内存占用", memPct, "%");
        html += meterRow("IO", snap.io_utilization !== null && snap.io_utilization !== undefined ? Math.round(snap.io_utilization * 100) : null, "%");
        html += "</div>";
        html += '<div class="node-meta-grid">';
        html += '<div><div class="meta-box-title">可用内存</div><div class="mono">' + formatBytes(snap.mem_available_bytes) + "</div></div>";
        html += '<div><div class="meta-box-title">可用磁盘</div><div class="mono">' + formatBytes(snap.disk_free_bytes) + "</div></div>";
        html += "</div>";
      } else {
        html += '<div class="empty-state" style="padding:12px;">本节点没有资源快照 · 显示为待核实</div>';
      }
      html += '<div class="meta-box-title" style="margin-top:8px;">持锁</div>';
      if (node.held_locks && node.held_locks.length) {
        html += '<div class="tag-list">' + node.held_locks.map(function (lock) {
          return '<span class="badge conflict-badge-lock mono">' + escapeHtml(lock.lock_id) + "</span>";
        }).join("") + "</div>";
      } else {
        html += '<div class="task-sub">无持锁记录</div>';
      }
      html += "</div>";
    });
    html += "</div>";

    html += '<div class="table-wrap" style="margin-top:14px;"><table><thead><tr>';
    ["冲突类型", "节点", "涉及任务", "区间", "证据", "说明"].forEach(function (h) { html += "<th>" + h + "</th>"; });
    html += "</tr></thead><tbody>";
    if (!conflicts.length) html += '<tr><td colspan="6" class="empty-state">当前筛选下没有冲突记录</td></tr>';
    conflicts.forEach(function (c) {
      var cls = c.conflict_type === "mutex" ? "conflict-badge-lock" : (c.conflict_type === "waterline" ? "conflict-badge-resource" : "conflict-badge-overlap");
      html += "<tr>";
      html += '<td><span class="badge ' + cls + '">' + escapeHtml(L.conflictLabel(c.conflict_type)) + "</span></td>";
      html += "<td>" + escapeHtml(c.node) + "</td>";
      html += "<td>" + c.tasks.map(function (t) {
        return '<a href="#" class="task-link mono" data-task-id="' + escapeHtml(t) + '">' + escapeHtml(t) + "</a>";
      }).join("<br>") + "</td>";
      html += '<td class="mono">' + escapeHtml(L.formatLocal(c.window_start)) + (c.window_end ? " ~ " + escapeHtml(L.formatLocal(c.window_end)) : "") + "</td>";
      html += '<td class="mono" style="color:var(--text-muted);">' + escapeHtml((c.evidence || []).join(", ")) + "</td>";
      html += "<td>" + escapeHtml(c.detail) + "</td>";
      html += "</tr>";
    });
    html += "</tbody></table></div>";
    container.innerHTML = html;
    container.querySelector("#conflictTypeSelect").addEventListener("change", function (e) {
      state.conflictTypeFilter = e.target.value;
      renderActiveTab();
    });
    container.querySelector("#conflictNodeSelect").addEventListener("change", function (e) {
      state.conflictNodeFilter = e.target.value;
      renderActiveTab();
    });
    container.querySelectorAll(".task-link").forEach(function (link) {
      link.addEventListener("click", function (e) {
        e.preventDefault();
        openDrawer(link.dataset.taskId);
      });
    });
  }

  /* ---- evidence drawer --------------------------------------------------- */

  function chainRow(key, value) {
    return '<div class="chain-step"><span class="chain-key">' + escapeHtml(key) + '</span><span class="chain-val mono">' + escapeHtml(value === null || value === undefined || value === "" ? "-" : value) + "</span></div>";
  }

  function openDrawer(taskId) {
    state.selectedTaskId = taskId;
    var chain = L.deriveEvidenceChain(state.projection, taskId);
    var body = $("drawerBody");
    if (!chain) {
      body.innerHTML = '<div class="empty-state">投影中没有任务 ' + escapeHtml(taskId) + "</div>";
    } else {
      var t = chain.task;
      $("drawerTitle").textContent = t.display_name;
      $("drawerSubtitle").textContent = t.task_id + " · " + t.node + " · " + L.categoryLabel(t.category);
      var html = "";

      html += '<div class="dual-status">';
      html += '<div class="status-box"><div class="status-box-label">视图状态</div>' + badge(t.state) + "</div>";
      html += '<div class="status-box"><div class="status-box-label">身份形态</div><span class="mono">' + escapeHtml(t.identity_shape) + "</span></div>";
      html += "</div>";

      html += '<div class="section-box"><div class="section-title">权威与责任</div><div class="chain-list">';
      html += chainRow("执行权威", t.authority.execution_authority);
      html += chainRow("队列权威", t.authority.queue_authority);
      html += chainRow("Worker 权威", t.authority.worker_authority);
      html += chainRow("触发源", t.authority.trigger_source);
      html += chainRow("业务回执 Owner", t.authority.business_receipt_owner);
      html += chainRow("入口", t.entrypoint);
      html += "</div></div>";

      if (t.unverified_fields && t.unverified_fields.length) {
        html += '<div class="alert-banner alert-warn"><strong>待核实字段</strong>'
          + escapeHtml(t.unverified_fields.join(", ")) + " — 登记时未取得现场回执，不做推断。</div>";
      }

      chain.obligations.forEach(function (o) {
        html += '<div class="section-box"><div class="section-title">业务义务 <span class="mono">' + escapeHtml(o.obligation_id) + "</span></div>";
        html += '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">'
          + badge(o.platform_status) + badge(o.business_outcome) + badge(o.receipt_status) + "</div>";
        html += '<div class="chain-list">';
        html += chainRow("幂等键", o.idempotency_key);
        html += chainRow("输出身份", o.output_identity);
        html += chainRow("业务日", o.business_date);
        html += chainRow("截止时间", o.completion_deadline_at ? L.formatLocal(o.completion_deadline_at) : "-");
        if (o.business_admission_epoch !== null && o.business_admission_epoch !== undefined)
          html += chainRow("业务准入代际", o.business_admission_epoch);
        if (o.reason_code) html += chainRow("原因码", o.reason_code);
        if (o.receipt) {
          html += chainRow("业务回执", o.receipt.receipt_id);
          html += chainRow("输出摘要", o.receipt.output_sha256);
        }
        html += "</div>";
        var related = chain.attempts.filter(function (a) { return o.attempt_ids.indexOf(a.attempt_id) !== -1; });
        related.forEach(function (a) { html += attemptBlock(a); });
        html += "</div>";
      });

      var taskLevel = chain.attempts.filter(function (a) { return !a.obligation_id; });
      if (taskLevel.length) {
        html += '<div class="section-box"><div class="section-title">任务级运行事实（无业务义务形态）</div>';
        taskLevel.forEach(function (a) { html += attemptBlock(a); });
        html += "</div>";
      }

      if (chain.conflicts.length) {
        html += '<div class="section-box"><div class="section-title">冲突记录</div>';
        chain.conflicts.forEach(function (c) {
          html += '<div class="alert-banner alert-warn">' + escapeHtml(L.conflictLabel(c.conflict_type))
            + " · " + escapeHtml(c.detail) + "</div>";
        });
        html += "</div>";
      }

      if (t.control && t.control.length) {
        html += '<div class="seam-box"><div class="section-title">受控操作入口（只读登记，未接入）</div>';
        t.control.forEach(function (entry) {
          html += '<div style="margin-bottom:8px;"><strong>' + escapeHtml(entry.label) + "</strong>";
          html += '<div class="task-sub">权威：' + escapeHtml(entry.authority) + " · 面：" + escapeHtml(entry.surface || "-") + "</div>";
          html += '<div class="task-sub">前置条件：' + escapeHtml((entry.prerequisites || []).join("；") || "-") + "</div>";
          if (entry.note) html += '<div class="task-sub">' + escapeHtml(entry.note) + "</div>";
          html += '<div class="seam-actions"><button type="button" class="btn-seam" disabled>需要负责人批准 · 当前只读</button></div>';
          html += "</div>";
        });
        html += '<div class="seam-notice">本视图不提供触发、重试、暂停或调参能力；操作仍由登记权威执行。</div></div>';
      }
      body.innerHTML = html;
    }
    $("taskDrawer").classList.add("open");
    $("drawerBackdrop").classList.add("open");
  }

  function attemptBlock(a) {
    var html = '<div class="section-box" style="margin-top:8px;"><div class="section-title">执行尝试 <span class="mono">' + escapeHtml(a.attempt_id) + "</span> " + badge(a.platform_status) + "</div>";
    html += '<div class="chain-list">';
    html += chainRow("平台运行引用", a.platform_run_ref);
    html += chainRow("投递 intent", a.dispatch_intent_id);
    html += chainRow("开始", a.started_at ? L.formatLocal(a.started_at) : "-");
    html += chainRow("结束", a.ended_at ? L.formatLocal(a.ended_at) : "进行中/未知");
    html += chainRow("宿主/单元", a.host_detail);
    html += chainRow("cgroup", a.cgroup_path);
    html += chainRow("退出码", a.exit_code === null || a.exit_code === undefined ? "-" : a.exit_code);
    if (a.failure_class) html += chainRow("失败类别", a.failure_class);
    if (a.platform_attempt_generation !== null && a.platform_attempt_generation !== undefined)
      html += chainRow("平台尝试代际", a.platform_attempt_generation);
    if (a.business_admission_epoch !== null && a.business_admission_epoch !== undefined)
      html += chainRow("业务准入代际", a.business_admission_epoch);
    html += chainRow("输入闭包摘要", a.input_manifest_sha256);
    html += chainRow("清理确认", a.cleanup_confirmed === true ? "已确认" : (a.cleanup_confirmed === false ? "未确认" : "未知"));
    if (a.note) html += chainRow("备注", a.note);
    html += chainRow("证据来源", (a.evidence || {}).source_id + " · 观测 " + ((a.evidence || {}).observed_at ? L.formatLocal(a.evidence.observed_at) : "-"));
    html += "</div>";
    (a.receipts || []).forEach(function (r) {
      html += '<div class="chain-step" style="margin-top:4px;"><span class="chain-key">回执</span><span class="chain-val mono">'
        + escapeHtml(r.receipt_id) + " · " + escapeHtml(L.outcomeLabel(r.business_outcome)) + " · 输出 " + escapeHtml(L.shortSha(r.output_sha256)) + "</span></div>";
    });
    (a.locks || []).forEach(function (lock) {
      html += '<div class="chain-step" style="margin-top:4px;"><span class="chain-key">锁</span><span class="chain-val mono">'
        + escapeHtml(lock.lock_id) + " · " + escapeHtml(lock.state) + (lock.released_at ? " · 释放 " + escapeHtml(L.formatLocal(lock.released_at)) : "") + "</span></div>";
    });
    (a.alerts || []).forEach(function (alert) {
      html += '<div class="alert-banner alert-danger" style="margin-top:6px;">' + escapeHtml(alert.severity)
        + " · " + escapeHtml(alert.summary || "") + (alert.sent_at ? " · " + escapeHtml(L.formatLocal(alert.sent_at)) : "") + "</div>";
    });
    (a.resource_snapshots || []).forEach(function (snap) {
      html += '<div class="chain-step" style="margin-top:4px;"><span class="chain-key">资源快照</span><span class="chain-val mono">'
        + escapeHtml(snap.snapshot_id) + " · CPU " + (snap.cpu_utilization === null || snap.cpu_utilization === undefined ? "-" : Math.round(snap.cpu_utilization * 100) + "%")
        + " · 可用内存 " + (snap.mem_available_bytes ? (snap.mem_available_bytes / 1073741824).toFixed(1) + " GiB" : "-") + "</span></div>";
    });
    html += "</div>";
    return html;
  }

  function closeDrawer() {
    state.selectedTaskId = null;
    $("taskDrawer").classList.remove("open");
    $("drawerBackdrop").classList.remove("open");
  }

  /* ---- tabs, refresh, boot ----------------------------------------------- */

  var TAB_RENDERERS = {
    today: renderTodayTab,
    timeline: renderTimelineTab,
    failures: renderFailuresTab,
    backfill: renderBackfillTab,
    resources: renderResourcesTab
  };

  function renderActiveTab() {
    var container = $("tabContent");
    if (!state.projection) {
      container.innerHTML = '<div class="empty-state">投影尚未加载</div>';
      return;
    }
    (TAB_RENDERERS[state.activeTab] || renderTodayTab)(container);
  }

  function updateTabCounts() {
    var doc = state.projection;
    if (!doc) return;
    $("cnt-today").textContent = String((doc.tasks || []).length);
    $("cnt-timeline").textContent = String((doc.attempts || []).length);
    $("cnt-failures").textContent = String(L.deriveFailureRows(doc).length);
    $("cnt-backfill").textContent = String(L.deriveBackfillRows(doc).length);
    $("cnt-resources").textContent = String((doc.conflicts || []).length);
  }

  function renderAll() {
    renderTopbar();
    renderKpis();
    updateTabCounts();
    renderActiveTab();
  }

  function refresh() {
    return loadProjection().then(function () {
      renderAll();
    }).catch(function () {
      var container = $("tabContent");
      if (!state.projection) {
        container.innerHTML = '<div class="empty-state">投影不可用：' + escapeHtml(state.lastError || "未知错误")
          + "<br>本页不提供任何降级猜测数据。请确认只读服务或内嵌 fixture。</div>";
      }
    });
  }

  function bindRowClicks(container) {
    container.querySelectorAll("tr.clickable-row").forEach(function (row) {
      row.addEventListener("click", function (e) {
        if (e.target.closest("button")) return;
        openDrawer(row.dataset.taskId);
      });
    });
    container.querySelectorAll(".btn-evidence").forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        openDrawer(btn.dataset.evidenceId);
      });
    });
  }

  document.querySelectorAll(".tab-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      document.querySelectorAll(".tab-btn").forEach(function (other) { other.classList.remove("active"); });
      btn.classList.add("active");
      state.activeTab = btn.dataset.tab;
      renderActiveTab();
    });
  });

  $("manualRefreshBtn").addEventListener("click", refresh);
  $("closeDrawerBtn").addEventListener("click", closeDrawer);
  $("drawerBackdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeDrawer();
  });

  $("autoRefreshToggle").addEventListener("change", function (e) {
    state.autoRefresh = e.target.checked;
  });

  window.setInterval(function () {
    if (!state.autoRefresh) return;
    if (state.sourceMode === "api" || state.sourceMode === "fixture-api") {
      refresh();
    }
  }, 30000);

  refresh();
})();

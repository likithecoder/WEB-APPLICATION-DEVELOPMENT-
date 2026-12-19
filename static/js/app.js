/* QueryCraft — SQL Query Generator Frontend Controller. */
(function () {
  "use strict";

  const { highlightSQL, escapeHtml } = window.SQLHighlighter;

  const DATA_TYPES = [
    "INT", "BIGINT", "VARCHAR(100)", "TEXT", "DECIMAL(10,2)",
    "FLOAT", "DATE", "DATETIME", "BOOLEAN"
  ];

  const state = {
    view: "home",
    dialect: "mysql",
    presets: [],
    currentPresetId: "ecommerce",
    schema: [],
    lastGeneratedSql: "",
    currentResults: { columns: [], rows: [], sortCol: -1, sortAsc: true },
    history: [],
    latestSuggestion: "",
  };

  // ---------- Helpers ----------
  const $ = (id) => document.getElementById(id);

  function showToast(msg, type = "") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s ease";
      setTimeout(() => el.remove(), 260);
    }, 2800);
  }

  function setAlert(id, msg, type = "error") {
    const el = $(id);
    if (!msg) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.className = `inline-alert ${type}`;
    el.textContent = msg;
    el.hidden = false;
  }

  function setBtnLoading(btn, loading, loadingText) {
    const spinner = btn.querySelector(".btn-spinner");
    const label = btn.querySelector(".btn-label");
    const icon = btn.querySelector(".btn-icon");
    if (loading) {
      btn.disabled = true;
      if (spinner) spinner.hidden = false;
      if (icon) icon.style.display = "none";
      if (label && loadingText) {
        label.dataset.orig = label.textContent;
        label.textContent = loadingText;
      }
    } else {
      btn.disabled = false;
      if (spinner) spinner.hidden = true;
      if (icon) icon.style.display = "";
      if (label && label.dataset.orig) {
        label.textContent = label.dataset.orig;
      }
    }
  }

  async function apiFetch(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  // ---------- Theme ----------
  function initTheme() {
    const saved = localStorage.getItem("qc-theme") || "light";
    document.documentElement.setAttribute("data-theme", saved);
    $("themeToggle").addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("qc-theme", next);
    });
  }

  // ---------- Navigation ----------
  function switchView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    const target = $(`view-${viewName}`);
    if (target) target.classList.add("active");

    document.querySelectorAll(".nav-link").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.nav === viewName);
    });
    $("navLinks").classList.remove("open");
    if (viewName === "history") loadHistory();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function initNav() {
    document.addEventListener("click", (e) => {
      const navTarget = e.target.closest("[data-nav]");
      if (navTarget) {
        e.preventDefault();
        switchView(navTarget.dataset.nav);
      }
    });
    $("mobileMenuBtn").addEventListener("click", () => {
      $("navLinks").classList.toggle("open");
    });
  }

  // ---------- Hero Preview ----------
  function initHeroPreview() {
    const sample =
`SELECT c.name,
       COUNT(o.id) AS total_orders,
       ROUND(SUM(o.total_amount), 2) AS total_spent
FROM customers c
INNER JOIN orders o ON c.id = o.customer_id
GROUP BY c.id, c.name
ORDER BY total_spent DESC
LIMIT 5;`;
    $("heroPreviewCode").innerHTML = highlightSQL(sample);

    $("tryExampleBtn").addEventListener("click", () => {
      switchView("generator");
      const example = "Find the top 5 customers by total spending";
      $("promptInput").value = example;
      updateCharCount();
      handleGenerate();
    });
  }

  // ---------- Health & Presets ----------
  async function initBackendData() {
    try {
      const health = await apiFetch("/api/health");
      $("dbStatusPill").innerHTML = `<span class="dot"></span> ${escapeHtml(health.database.label)}`;
      $("llmStatusPill").innerHTML = `<span class="dot"></span> ${escapeHtml(health.llm.label)}`;
    } catch {
      $("dbStatusPill").innerHTML = `<span class="dot" style="background:#dc2626"></span> Offline`;
      $("llmStatusPill").innerHTML = `<span class="dot" style="background:#dc2626"></span> Unavailable`;
    }

    try {
      const data = await apiFetch("/api/presets");
      state.presets = data.presets || [];
      loadPreset("ecommerce");
    } catch {
      showToast("Failed to load schema presets.", "error");
    }
    loadHistory(true);
  }

  function loadPreset(presetId) {
    const preset = state.presets.find((p) => p.id === presetId) || state.presets[0];
    if (!preset) return;
    state.currentPresetId = preset.id;
    state.schema = JSON.parse(JSON.stringify(preset.tables));
    $("presetSelect").value = preset.id;
    renderSchema();
    renderSamples(preset.samples || []);
  }

  function renderSamples(samples) {
    const wrap = $("sampleChips");
    wrap.innerHTML = "";
    samples.forEach((s) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sample-chip";
      const lvlClass = (s.level || "beginner").toLowerCase();
      btn.innerHTML = `<span class="lvl-dot ${lvlClass}" title="${escapeHtml(s.level)}"></span>${escapeHtml(s.prompt)}`;
      btn.addEventListener("click", () => {
        $("promptInput").value = s.prompt;
        updateCharCount();
        setAlert("promptError", "");
        $("promptInput").focus();
      });
      wrap.appendChild(btn);
    });
  }

  // ---------- Schema Builder ----------
  function renderSchema() {
    const container = $("schemaList");
    container.innerHTML = "";
    if (!state.schema.length) {
      container.innerHTML = `<p class="muted small">No tables yet. Click <strong>+ Add Table</strong> or <strong>Import DDL</strong>.</p>`;
      return;
    }

    state.schema.forEach((tbl, tIdx) => {
      const card = document.createElement("div");
      card.className = "table-card";

      const head = document.createElement("div");
      head.className = "table-card-head";
      head.innerHTML = `<span class="tbl-name">▤ ${escapeHtml(tbl.name)}</span>`;
      const delTbl = document.createElement("button");
      delTbl.className = "tiny-del";
      delTbl.title = `Delete table ${tbl.name}`;
      delTbl.textContent = "✕";
      delTbl.addEventListener("click", () => {
        state.schema.splice(tIdx, 1);
        renderSchema();
      });
      head.appendChild(delTbl);
      card.appendChild(head);

      tbl.columns.forEach((col, cIdx) => {
        const row = document.createElement("div");
        row.className = "col-row";
        const tags = [];
        if (col.primary_key) tags.push(`<span class="key-tag pk">PK</span>`);
        if (col.foreign_key) tags.push(`<span class="key-tag fk" title="FK → ${escapeHtml(col.foreign_key)}">FK</span>`);
        row.innerHTML = `
          <span class="col-name" title="${escapeHtml(col.name)}">${escapeHtml(col.name)}</span>
          <span class="col-meta">${tags.join("")}<span class="type-tag">${escapeHtml(col.type)}</span></span>
        `;
        const delCol = document.createElement("button");
        delCol.className = "tiny-del";
        delCol.title = `Remove column ${col.name}`;
        delCol.textContent = "×";
        delCol.addEventListener("click", () => {
          tbl.columns.splice(cIdx, 1);
          renderSchema();
        });
        row.appendChild(delCol);
        card.appendChild(row);
      });

      // Inline Add Column row
      const form = document.createElement("form");
      form.className = "add-col-form";
      const opts = DATA_TYPES.map((dt) => `<option value="${dt}">${dt}</option>`).join("");
      form.innerHTML = `
        <input type="text" placeholder="new_column" required aria-label="Column name" />
        <select aria-label="Data type">${opts}</select>
        <button type="submit" class="btn btn-secondary btn-xs" title="Add column">+</button>
      `;
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const cname = form.querySelector("input").value.trim().replace(/\s+/g, "_");
        const ctype = form.querySelector("select").value;
        if (!cname) return;
        if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(cname)) {
          showToast("Column name must start with a letter and contain only letters, numbers, or _.", "error");
          return;
        }
        tbl.columns.push({ name: cname, type: ctype, primary_key: false, foreign_key: "" });
        renderSchema();
      });
      card.appendChild(form);
      container.appendChild(card);
    });
  }

  function buildDdlFromSchema() {
    return state.schema
      .map((tbl) => {
        const lines = tbl.columns.map((c) => {
          const pk = c.primary_key ? " PRIMARY KEY" : "";
          return `  ${c.name} ${c.type}${pk}`;
        });
        tbl.columns.forEach((c) => {
          if (c.foreign_key && c.foreign_key.includes(".")) {
            const [rt, rc] = c.foreign_key.split(".");
            lines.push(`  FOREIGN KEY (${c.name}) REFERENCES ${rt}(${rc})`);
          }
        });
        return `CREATE TABLE ${tbl.name} (\n${lines.join(",\n")}\n);`;
      })
      .join("\n\n");
  }

  // ---------- Dialect ----------
  function setDialect(dialect) {
    state.dialect = dialect;
    document.querySelectorAll(".dialect-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.dialect === dialect);
    });
    const labels = { mysql: "MySQL", postgresql: "PostgreSQL", sqlite: "SQLite" };
    const badge = $("editorDialectBadge");
    badge.className = `dialect-chip ${dialect}`;
    badge.textContent = labels[dialect] || dialect.toUpperCase();
  }

  // ---------- SQL Editor Highlighting & Sync ----------
  function syncEditor() {
    const ta = $("sqlEditor");
    const pre = $("sqlHighlight");
    const gutter = $("lineNumbers");
    const val = ta.value;

    pre.innerHTML = highlightSQL(val);
    const lines = Math.max(1, val.split("\n").length);
    gutter.textContent = Array.from({ length: lines }, (_, i) => i + 1).join("\n");

    // Auto-grow editor cleanly
    ta.style.height = "auto";
    const h = Math.max(170, ta.scrollHeight);
    ta.style.height = `${h}px`;
    pre.style.minHeight = `${h}px`;

    // Edited badge
    const dirty = Boolean(state.lastGeneratedSql && val.trim() !== state.lastGeneratedSql.trim());
    $("editedBadge").hidden = !dirty;
  }

  function setEditorSql(sql, markGenerated = false) {
    $("sqlEditor").value = sql || "";
    if (markGenerated) state.lastGeneratedSql = sql || "";
    syncEditor();
  }

  // ---------- Prompt & Generation ----------
  function updateCharCount() {
    $("charCount").textContent = `${$("promptInput").value.length} / 1500`;
  }

  async function handleGenerate() {
    const prompt = $("promptInput").value.trim();
    setAlert("promptError", "");
    setAlert("engineNote", "");

    if (!prompt) {
      setAlert("promptError", "Please describe your query in plain English first, or click one of the sample prompts above.");
      $("promptInput").focus();
      return;
    }
    if (prompt.length < 4) {
      setAlert("promptError", "Please enter a clearer description (at least 4 characters).");
      return;
    }

    const genBtn = $("generateBtn");
    setBtnLoading(genBtn, true, "Generating...");
    $("generatingBar").hidden = false;

    try {
      const data = await apiFetch("/api/generate", {
        method: "POST",
        body: JSON.stringify({
          prompt,
          dialect: state.dialect,
          schema: state.schema,
          schema_preset: state.currentPresetId,
        }),
      });

      setEditorSql(data.sql, true);
      $("engineBadge").textContent = data.engine_label || "Engine";
      $("engineBadge").hidden = false;
      if (data.note) setAlert("engineNote", data.note, "info");

      renderExplanation(data.explanation);
      renderValidation(data.validation);
      loadHistory(true);
      showToast("SQL query generated!", "success");
    } catch (err) {
      setAlert("promptError", err.message, "error");
    } finally {
      setBtnLoading(genBtn, false);
      $("generatingBar").hidden = true;
    }
  }

  // ---------- Validation & Auto-Fix ----------
  function renderValidation(val) {
    const panel = $("validationPanel");
    if (!val) {
      panel.hidden = true;
      return;
    }
    const errors = val.errors || [];
    const warnings = val.warnings || [];
    const fixes = val.fixes || [];
    state.latestSuggestion = val.suggested_sql || "";

    if (!errors.length && !warnings.length) {
      panel.hidden = false;
      panel.innerHTML = `
        <div class="validation-head">
          <strong style="color:var(--success)">✓ No errors detected — Safe read-only SELECT query</strong>
        </div>`;
      return;
    }

    const canFix = fixes.length > 0 && val.safe && val.suggested_sql && val.suggested_sql.trim() !== $("sqlEditor").value.trim();
    const listItems = [
      ...errors.map((e) => `<li class="err"><strong>[${escapeHtml(e.code)}]</strong> ${escapeHtml(e.message)}</li>`),
      ...warnings.map((w) => `<li class="warn"><strong>[${escapeHtml(w.code)}]</strong> ${escapeHtml(w.message)}</li>`),
    ].join("");

    panel.hidden = false;
    panel.innerHTML = `
      <div class="validation-head">
        <strong style="color:${errors.length ? "var(--danger)" : "var(--warning)"}">
          ${errors.length ? `⚠ Found ${errors.length} error(s)` : "ℹ Suggestions found"}${warnings.length && errors.length ? ` and ${warnings.length} warning(s)` : ""}
        </strong>
        ${canFix ? `<button class="btn btn-primary btn-xs" id="applyFixBtn">Auto-Fix Query (${fixes.length})</button>` : ""}
      </div>
      <ul class="val-list">${listItems}</ul>
    `;

    const applyBtn = $("applyFixBtn");
    if (applyBtn) {
      applyBtn.addEventListener("click", async () => {
        setEditorSql(state.latestSuggestion, false);
        showToast(`Applied ${fixes.length} fix(es)!`, "success");
        const fixSummary = fixes.map((f) => `<li class="fix">✓ ${escapeHtml(f)}</li>`).join("");
        panel.innerHTML = `
          <div class="validation-head"><strong style="color:var(--success)">✓ Query Auto-Corrected</strong></div>
          <ul class="val-list">${fixSummary}</ul>`;
        handleExplain();
      });
    }
  }

  async function handleValidate() {
    const sql = $("sqlEditor").value.trim();
    if (!sql) {
      showToast("Enter or generate a SQL query first.", "error");
      return;
    }
    try {
      const data = await apiFetch("/api/validate", {
        method: "POST",
        body: JSON.stringify({ sql, dialect: state.dialect, schema: state.schema }),
      });
      renderValidation(data.validation);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleFormat() {
    const sql = $("sqlEditor").value.trim();
    if (!sql) return;
    try {
      const data = await apiFetch("/api/format", {
        method: "POST",
        body: JSON.stringify({ sql }),
      });
      setEditorSql(data.sql, false);
      showToast("SQL formatted cleanly.");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // ---------- Explanation ----------
  function renderExplanation(exp) {
    if (!exp) return;
    const comp = exp.complexity || "Beginner";
    const badge = $("complexityBadge");
    badge.textContent = comp;
    badge.className = `complexity-badge ${comp.toLowerCase()}`;

    const breakdownHtml = (exp.breakdown || [])
      .map((item) => {
        const formatted = escapeHtml(item.text).replace(/`([^`]+)`/g, "<code>$1</code>");
        return `
          <div class="breakdown-item">
            <span class="clause-pill">${escapeHtml(item.clause)}</span>
            <span>${formatted}</span>
          </div>`;
      })
      .join("");

    const aggHtml = (exp.aggregates || []).length
      ? `<div class="agg-row">${exp.aggregates
          .map((a) => `<span class="agg-chip"><code>${escapeHtml(a.function)}</code> — ${escapeHtml(a.description)}</span>`)
          .join("")}</div>`
      : "";

    const tipsHtml = (exp.tips || []).length
      ? `<ul class="tips-list">${exp.tips
          .map((t) => `<li>${escapeHtml(t).replace(/`([^`]+)`/g, "<code>$1</code>")}</li>`)
          .join("")}</ul>`
      : "";

    $("explanationBody").innerHTML = `
      <div class="exp-summary">${escapeHtml(exp.summary)}</div>
      <div class="breakdown-list">${breakdownHtml}</div>
      ${aggHtml}
      ${tipsHtml}
    `;
  }

  async function handleExplain() {
    const sql = $("sqlEditor").value.trim();
    if (!sql) return;
    try {
      const data = await apiFetch("/api/explain", {
        method: "POST",
        body: JSON.stringify({ sql, dialect: state.dialect }),
      });
      renderExplanation(data.explanation);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // ---------- Safe Query Execution & Results Table ----------
  async function handleRun() {
    const sql = $("sqlEditor").value.trim();
    if (!sql) {
      showToast("Generate or enter a SELECT query first.", "error");
      return;
    }

    const runBtn = $("runBtn");
    setBtnLoading(runBtn, true, "Running...");
    try {
      const data = await apiFetch("/api/execute", {
        method: "POST",
        body: JSON.stringify({ sql }),
      });
      state.currentResults = {
        columns: data.columns || [],
        rows: data.rows || [],
        sortCol: -1,
        sortAsc: true,
      };
      $("rowCountBadge").textContent = `${data.row_count} row${data.row_count === 1 ? "" : "s"}${data.truncated ? " (capped)" : ""}`;
      $("rowCountBadge").hidden = false;
      $("execTimeBadge").textContent = `${data.execution_ms} ms`;
      $("execTimeBadge").hidden = false;
      $("resultsActions").hidden = !data.columns.length;
      $("resultSearch").value = "";
      renderResultsTable();
      showToast(`Executed in ${data.execution_ms} ms (${data.row_count} rows)`, "success");
    } catch (err) {
      $("rowCountBadge").hidden = true;
      $("execTimeBadge").hidden = true;
      $("resultsActions").hidden = true;
      $("resultsBody").innerHTML = `<div class="inline-alert error" style="margin-top:0">${escapeHtml(err.message)}</div>`;
      showToast("Execution blocked or failed.", "error");
    } finally {
      setBtnLoading(runBtn, false);
    }
  }

  function renderResultsTable() {
    const { columns, rows, sortCol, sortAsc } = state.currentResults;
    if (!columns.length) {
      $("resultsBody").innerHTML = `<div class="empty-state"><p>Query executed successfully, returning 0 columns.</p></div>`;
      return;
    }

    const filter = $("resultSearch").value.trim().toLowerCase();
    let displayRows = filter
      ? rows.filter((r) => r.some((cell) => String(cell ?? "").toLowerCase().includes(filter)))
      : [...rows];

    if (sortCol >= 0) {
      displayRows.sort((a, b) => {
        const av = a[sortCol], bv = b[sortCol];
        if (av === null && bv === null) return 0;
        if (av === null) return 1;
        if (bv === null) return -1;
        if (typeof av === "number" && typeof bv === "number") return sortAsc ? av - bv : bv - av;
        return sortAsc ? String(av).localeCompare(String(bv)) : String(bv).localeCompare(String(av));
      });
    }

    if (!displayRows.length) {
      $("resultsBody").innerHTML = `<div class="empty-state"><p>No rows match your query or filter.</p></div>`;
      return;
    }

    const thead = columns
      .map((c, idx) => {
        const arrow = sortCol === idx ? (sortAsc ? " ▲" : " ▼") : "";
        return `<th data-col="${idx}">${escapeHtml(c)}${arrow}</th>`;
      })
      .join("");

    const tbody = displayRows
      .map(
        (r) =>
          `<tr>${r
            .map((cell) =>
              cell === null || cell === undefined
                ? `<td><span class="null-badge">NULL</span></td>`
                : `<td>${escapeHtml(cell)}</td>`
            )
            .join("")}</tr>`
      )
      .join("");

    $("resultsBody").innerHTML = `
      <div class="table-scroll">
        <table class="results-table">
          <thead><tr>${thead}</tr></thead>
          <tbody>${tbody}</tbody>
        </table>
      </div>`;

    $("resultsBody").querySelectorAll("th[data-col]").forEach((th) => {
      th.addEventListener("click", () => {
        const colIdx = Number(th.dataset.col);
        if (state.currentResults.sortCol === colIdx) {
          state.currentResults.sortAsc = !state.currentResults.sortAsc;
        } else {
          state.currentResults.sortCol = colIdx;
          state.currentResults.sortAsc = true;
        }
        renderResultsTable();
      });
    });
  }

  // ---------- Copy & Downloads ----------
  async function copyText(text, successMsg = "Copied to clipboard!") {
    if (!text) {
      showToast("Nothing to copy yet.", "error");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const tmp = document.createElement("textarea");
      tmp.value = text;
      document.body.appendChild(tmp);
      tmp.select();
      document.execCommand("copy");
      tmp.remove();
    }
    showToast(successMsg, "success");
  }

  function downloadFile(content, filename, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function handleDownloadSql(sqlText, promptText) {
    const sql = (sqlText ?? $("sqlEditor").value).trim();
    if (!sql) {
      showToast("No SQL query to download.", "error");
      return;
    }
    const header = [
      `-- Generated by QueryCraft (SQL Query Generator)`,
      `-- Dialect: ${state.dialect.toUpperCase()}`,
      `-- Date: ${new Date().toISOString()}`,
      promptText ? `-- Prompt: ${promptText}` : null,
      "",
    ]
      .filter((line) => line !== null)
      .join("\n");
    downloadFile(header + sql + "\n", `query_${state.dialect}_${Date.now()}.sql`, "application/sql");
    showToast("Downloaded .sql file!", "success");
  }

  function handleExportCsv() {
    const { columns, rows } = state.currentResults;
    if (!columns.length) return;
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const csv = [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
    downloadFile(csv, `query_results_${Date.now()}.csv`, "text/csv;charset=utf-8;");
    showToast("Exported results as CSV!", "success");
  }

  // ---------- History ----------
  async function loadHistory(badgeOnly = false) {
    const search = $("historySearch").value.trim();
    const dialect = $("historyDialectFilter").value;
    const qs = new URLSearchParams();
    if (search) qs.set("search", search);
    if (dialect) qs.set("dialect", dialect);
    try {
      const data = await apiFetch(`/api/history?${qs.toString()}`);
      state.history = data.items || [];
      $("historyBadge").textContent = data.count || 0;
      if (!badgeOnly) renderHistory();
    } catch {
      if (!badgeOnly) {
        $("historyList").innerHTML = `<div class="inline-alert error">Could not load query history.</div>`;
      }
    }
  }

  function renderHistory() {
    const list = $("historyList");
    if (!state.history.length) {
      list.innerHTML = `
        <div class="card empty-state">
          <div class="empty-icon">🕘</div>
          <p>No saved queries yet. Head to <strong>Generate SQL</strong> to create your first query!</p>
          <button class="btn btn-primary btn-sm" data-nav="generator">Open Studio</button>
        </div>`;
      return;
    }

    list.innerHTML = "";
    state.history.forEach((item) => {
      const card = document.createElement("article");
      card.className = "card history-card";
      card.innerHTML = `
        <div class="history-top">
          <div>
            <p class="history-prompt">${escapeHtml(item.prompt)}</p>
            <div class="history-meta">
              <span class="dialect-chip ${escapeHtml(item.dialect)}">${escapeHtml(item.dialect)}</span>
              <span>• ${escapeHtml(item.schema_preset || "custom")}</span>
              <span>• ${escapeHtml(item.created_at || "")}</span>
            </div>
          </div>
          <div class="btn-group">
            <button class="star-btn ${item.is_favorite ? "active" : ""}" title="Toggle favorite">${item.is_favorite ? "★" : "☆"}</button>
            <button class="btn btn-secondary btn-xs load-btn">Load</button>
            <button class="btn btn-ghost btn-xs copy-h-btn">Copy</button>
            <button class="btn btn-ghost btn-xs dl-h-btn">Download</button>
            <button class="btn btn-danger-ghost btn-xs del-h-btn">Delete</button>
          </div>
        </div>
        <pre class="history-sql">${highlightSQL(item.sql_query)}</pre>
        ${item.explanation ? `<p class="history-explain">${escapeHtml(item.explanation)}</p>` : ""}
      `;

      card.querySelector(".star-btn").addEventListener("click", async () => {
        await apiFetch(`/api/history/${item.id}/favorite`, { method: "POST" });
        loadHistory();
      });
      card.querySelector(".load-btn").addEventListener("click", () => {
        switchView("generator");
        setDialect(item.dialect || "mysql");
        $("promptInput").value = item.prompt || "";
        updateCharCount();
        setEditorSql(item.sql_query || "", true);
        handleExplain();
        handleValidate();
      });
      card.querySelector(".copy-h-btn").addEventListener("click", () => copyText(item.sql_query));
      card.querySelector(".dl-h-btn").addEventListener("click", () => handleDownloadSql(item.sql_query, item.prompt));
      card.querySelector(".del-h-btn").addEventListener("click", async () => {
        await apiFetch(`/api/history/${item.id}`, { method: "DELETE" });
        showToast("Deleted history entry.");
        loadHistory();
      });
      list.appendChild(card);
    });
  }

  // ---------- Modals ----------
  function initModals() {
    // DDL Import
    $("importDdlBtn").addEventListener("click", () => {
      setAlert("ddlError", "");
      $("ddlModal").hidden = false;
    });
    const closeDdl = () => { $("ddlModal").hidden = true; };
    $("closeDdlModal").addEventListener("click", closeDdl);
    $("cancelDdlBtn").addEventListener("click", closeDdl);
    $("parseDdlBtn").addEventListener("click", async () => {
      const ddl = $("ddlInput").value.trim();
      setAlert("ddlError", "");
      try {
        const data = await apiFetch("/api/parse-ddl", {
          method: "POST",
          body: JSON.stringify({ ddl }),
        });
        state.schema = data.tables;
        state.currentPresetId = "custom";
        renderSchema();
        closeDdl();
        showToast(`Loaded ${data.count} table(s) from DDL!`, "success");
      } catch (err) {
        setAlert("ddlError", err.message, "error");
      }
    });

    // Export DDL
    $("exportDdlBtn").addEventListener("click", () => {
      const ddl = buildDdlFromSchema();
      if (!ddl) return showToast("No tables to export.", "error");
      downloadFile(ddl + "\n", `schema_${state.currentPresetId}.sql`, "application/sql");
      showToast("Schema DDL exported!", "success");
    });

    // Add Table
    $("addTableBtn").addEventListener("click", () => {
      setAlert("addTableError", "");
      $("newTableName").value = "";
      $("addTableModal").hidden = false;
      $("newTableName").focus();
    });
    const closeTbl = () => { $("addTableModal").hidden = true; };
    $("closeAddTableModal").addEventListener("click", closeTbl);
    $("cancelAddTableBtn").addEventListener("click", closeTbl);
    $("confirmAddTableBtn").addEventListener("click", () => {
      const name = $("newTableName").value.trim().replace(/\s+/g, "_");
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
        return setAlert("addTableError", "Enter a valid table name (letters, numbers, underscores; starting with a letter).");
      }
      if (state.schema.some((t) => t.name.toLowerCase() === name.toLowerCase())) {
        return setAlert("addTableError", `Table '${name}' already exists.`);
      }
      state.schema.push({
        name,
        columns: [
          { name: "id", type: "INT", primary_key: true, foreign_key: "" },
          { name: "name", type: "VARCHAR(100)", primary_key: false, foreign_key: "" },
        ],
      });
      state.currentPresetId = "custom";
      renderSchema();
      closeTbl();
      showToast(`Added table '${name}'`, "success");
    });
  }

  // ---------- Bind Events ----------
  function initEvents() {
    document.querySelectorAll(".dialect-btn").forEach((btn) => {
      btn.addEventListener("click", () => setDialect(btn.dataset.dialect));
    });
    $("presetSelect").addEventListener("change", (e) => loadPreset(e.target.value));
    $("promptInput").addEventListener("input", updateCharCount);
    $("promptInput").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        handleGenerate();
      }
    });
    $("clearPromptBtn").addEventListener("click", () => {
      $("promptInput").value = "";
      updateCharCount();
      setAlert("promptError", "");
    });
    $("generateBtn").addEventListener("click", handleGenerate);

    const ta = $("sqlEditor");
    ta.addEventListener("input", syncEditor);
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Tab") {
        e.preventDefault();
        const start = ta.selectionStart;
        ta.value = ta.value.slice(0, start) + "  " + ta.value.slice(ta.selectionEnd);
        ta.selectionStart = ta.selectionEnd = start + 2;
        syncEditor();
      } else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        handleRun();
      }
    });

    $("formatBtn").addEventListener("click", handleFormat);
    $("validateBtn").addEventListener("click", handleValidate);
    $("reExplainBtn").addEventListener("click", handleExplain);
    $("copyBtn").addEventListener("click", async () => {
      await copyText($("sqlEditor").value.trim(), "SQL query copied!");
      $("copyBtnText").textContent = "Copied!";
      setTimeout(() => ($("copyBtnText").textContent = "Copy"), 1500);
    });
    $("downloadBtn").addEventListener("click", () => handleDownloadSql(null, $("promptInput").value.trim()));
    $("runBtn").addEventListener("click", handleRun);
    $("resultSearch").addEventListener("input", renderResultsTable);
    $("exportCsvBtn").addEventListener("click", handleExportCsv);

    // History filters
    let searchTimer;
    $("historySearch").addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadHistory(), 220);
    });
    $("historyDialectFilter").addEventListener("change", () => loadHistory());
    $("clearHistoryBtn").addEventListener("click", async () => {
      if (!state.history.length) return;
      if (!confirm("Delete all saved query history?")) return;
      await apiFetch("/api/history", { method: "DELETE" });
      showToast("Query history cleared.");
      loadHistory();
    });
  }

  // ---------- Boot ----------
  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    initNav();
    initHeroPreview();
    initModals();
    initEvents();
    syncEditor();
    initBackendData();
  });
})();

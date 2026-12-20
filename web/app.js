import { parseCanonicalJson } from "./runtime/canonical.js";

const BUILTIN_SCENARIOS = [
  {
    schema_version: "1.0",
    scenario_id: "lost-ack",
    title: "Lost acknowledgement on replacement order",
    identity: { namespace: "orders", operation_id: "op-replace-101" },
    actor: "agent-fulfillment",
    action: "create_replacement_order",
    target: "warehouse-east",
    payload: { order_id: "ord-9001", sku: "WIDGET-42", quantity: 1 },
    policy: { require_approval: false },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: { lost_ack_attempts: [1] },
  },
  {
    schema_version: "1.0",
    scenario_id: "normal-success",
    title: "Normal replacement order with delivered acknowledgement",
    identity: { namespace: "orders", operation_id: "op-replace-102" },
    actor: "agent-fulfillment",
    action: "create_replacement_order",
    target: "warehouse-east",
    payload: { order_id: "ord-9002", sku: "WIDGET-42", quantity: 1 },
    policy: { require_approval: false },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: { lost_ack_attempts: [] },
  },
  {
    schema_version: "1.0",
    scenario_id: "s3-crash-before-dedup",
    title: "S3 receiver crash after effect before dedup persistence",
    identity: { namespace: "orders", operation_id: "op-replace-105" },
    actor: "agent-fulfillment",
    action: "create_replacement_order",
    target: "warehouse-east",
    payload: { order_id: "ord-9005", sku: "WIDGET-42", quantity: 1 },
    policy: { require_approval: false },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: {
      lost_ack_attempts: [1],
      failure_rules: [{ fault_type: "receiver_crash_after_effect_before_dedup", attempt_number: 1, restart_after_ticks: 2 }],
    },
  },
];

let worker = null;
let reqSeq = 0;
let activeReqId = null;
let lastResult = null;
let traceIndex = 0;
let customScenario = null;

const $ = (id) => document.getElementById(id);

function createWorker() {
  if (worker) worker.terminate();
  worker = new Worker(new URL("./workers/simulation.worker.js", import.meta.url), { type: "module" });
  worker.onmessage = (ev) => {
    const msg = ev.data;
    if (!msg || msg.request_id !== activeReqId) return; // Ignore stale responses
    activeReqId = null;
    $("cancel-btn").disabled = true;
    if (msg.status === "ok") {
      $("status-banner").textContent = "Completed (Web Worker)";
      if (msg.result) renderSingle(msg.result);
      else if (msg.results) renderComparison(msg.results);
    } else {
      $("status-banner").textContent = `Error (${msg.status}): ${msg.error}`;
    }
  };
  worker.onerror = (err) => {
    $("status-banner").textContent = `Worker error: ${err.message}`;
    $("cancel-btn").disabled = true;
  };
}

function getEffectiveScenario() {
  const base = customScenario ?? BUILTIN_SCENARIOS.find((s) => s.scenario_id === $("scenario-select").value);
  const sc = JSON.parse(JSON.stringify(base));
  const pMode = $("policy-select").value;
  const fMode = $("fault-select").value;
  if (pMode === "no_approval_required") {
    sc.policy = { require_approval: false };
  } else {
    sc.policy = {
      mode: pMode,
      fault_mode: fMode,
      result_access_actors: [sc.actor],
      approvals: [
        {
          approval_id: "apr-ui-1",
          issuer: "issuer-ops",
          actor: sc.actor,
          namespace: sc.identity.namespace,
          operation_id: sc.identity.operation_id,
          action: sc.action,
          target: sc.target,
          payload_digest: "sha256:placeholder",
          valid_from_tick: 0,
          expires_at_tick: 100,
          single_use: pMode === "single_use_approval",
        },
      ],
    };
  }
  return sc;
}

function renderSingle(res) {
  lastResult = res;
  $("comparison-wrap").hidden = true;
  $("summary-cards").innerHTML = "";
  for (const [label, val] of [
    ["Strategy", res.strategy],
    ["Attempts", String(res.attempt_count)],
    ["Effects", String(res.committed_effect_count)],
    ["Worker Outcome", res.final_worker_outcome],
    ["Witnesses", String(res.witnesses.length)],
  ]) {
    const card = document.createElement("div");
    card.className = "card";
    const l = document.createElement("div");
    l.className = "card-label";
    l.textContent = label;
    const v = document.createElement("div");
    v.className = "card-value";
    v.textContent = val;
    card.append(l, v);
    $("summary-cards").appendChild(card);
  }

  const wk = $("worker-knowledge");
  wk.innerHTML = "";
  for (const a of res.attempts) {
    const li = document.createElement("li");
    li.textContent = `${a.attempt_id} (attempt ${a.attempt_number}): ${a.observed_outcome}`;
    wk.appendChild(li);
  }

  const rt = $("receiver-truth");
  rt.innerHTML = "";
  for (const e of res.committed_effects) {
    const li = document.createElement("li");
    li.textContent = `${e.effect_id} @ tick ${e.committed_at_tick} (${e.identity.namespace}:${e.identity.operation_id})`;
    rt.appendChild(li);
  }

  const invList = $("invariants-list");
  invList.innerHTML = "";
  for (const inv of res.invariants) {
    const row = document.createElement("div");
    row.className = "inv-row";
    const name = document.createElement("span");
    name.textContent = inv.invariant_id;
    const badge = document.createElement("span");
    badge.className = `badge ${inv.status}`;
    badge.textContent = inv.status;
    row.append(name, badge);
    invList.appendChild(row);
  }

  if (res.witnesses.length > 0) {
    $("witness-actions").hidden = false;
    $("repro-cmd").textContent = res.witnesses[0].reproduction.command;
  } else {
    $("witness-actions").hidden = true;
  }

  traceIndex = 0;
  renderTrace();
}

function renderComparison(results) {
  if (results.length > 0) renderSingle(results[results.length - 1]);
  $("comparison-wrap").hidden = false;
  const tbody = $("comparison-body");
  tbody.innerHTML = "";
  for (const r of results) {
    const tr = document.createElement("tr");
    for (const val of [r.strategy, String(r.attempt_count), String(r.committed_effect_count), r.final_worker_outcome, String(r.witnesses.length)]) {
      const td = document.createElement("td");
      td.textContent = val;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
}

function renderTrace() {
  if (!lastResult || !lastResult.trace.length) {
    $("trace-counter").textContent = "0 / 0";
    $("trace-detail").textContent = "No trace events.";
    return;
  }
  const ev = lastResult.trace[traceIndex];
  $("trace-counter").textContent = `${traceIndex + 1} / ${lastResult.trace.length}`;
  $("trace-detail").textContent = JSON.stringify(ev, null, 2);
}

function init() {
  const sel = $("scenario-select");
  for (const s of BUILTIN_SCENARIOS) {
    const opt = document.createElement("option");
    opt.value = s.scenario_id;
    opt.textContent = `${s.scenario_id} — ${s.title}`;
    sel.appendChild(opt);
  }

  createWorker();

  $("run-btn").addEventListener("click", () => {
    reqSeq += 1;
    activeReqId = `req-${reqSeq}`;
    $("cancel-btn").disabled = false;
    $("status-banner").textContent = "Running in Web Worker...";
    worker.postMessage({
      request_id: activeReqId,
      type: "run",
      scenario: getEffectiveScenario(),
      strategy: $("strategy-select").value,
    });
  });

  $("compare-btn").addEventListener("click", () => {
    reqSeq += 1;
    activeReqId = `req-${reqSeq}`;
    $("cancel-btn").disabled = false;
    $("status-banner").textContent = "Comparing S1–S4 in Web Worker...";
    worker.postMessage({
      request_id: activeReqId,
      type: "compare",
      scenario: getEffectiveScenario(),
      strategies: ["S1", "S2", "S3", "S4"],
    });
  });

  $("cancel-btn").addEventListener("click", () => {
    activeReqId = null;
    createWorker();
    $("cancel-btn").disabled = true;
    $("status-banner").textContent = "Cancelled (Worker terminated and recreated)";
  });

  $("trace-first").addEventListener("click", () => { traceIndex = 0; renderTrace(); });
  $("trace-prev").addEventListener("click", () => { if (traceIndex > 0) traceIndex--; renderTrace(); });
  $("trace-next").addEventListener("click", () => { if (lastResult && traceIndex < lastResult.trace.length - 1) traceIndex++; renderTrace(); });
  $("trace-last").addEventListener("click", () => { if (lastResult && lastResult.trace.length) traceIndex = lastResult.trace.length - 1; renderTrace(); });

  $("import-input").addEventListener("change", async (ev) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      customScenario = parseCanonicalJson(text);
      $("status-banner").textContent = `Imported scenario: ${customScenario.scenario_id}`;
    } catch (err) {
      $("status-banner").textContent = `Import error: ${err.message}`;
    }
  });

  $("export-scenario-btn").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(getEffectiveScenario(), null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "scenario.json";
    a.click();
    URL.revokeObjectURL(url);
  });

  $("download-witness-btn").addEventListener("click", () => {
    if (!lastResult || !lastResult.witnesses.length) return;
    const w = lastResult.witnesses[0];
    const blob = new Blob([JSON.stringify(w, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `witness-${w.strategy}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });
}

init();

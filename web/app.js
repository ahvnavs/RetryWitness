const BUILTIN_SCENARIOS = [
  {
    schema_version: "1.0",
    scenario_id: "lost-ack",
    title: "Lost acknowledgement on replacement order",
    identity: { namespace: "orders", operation_id: "op-replace-101" },
    actor: "agent-fulfillment",
    action: "create_replacement_order",
    target: "warehouse-east",
    payload: { order_id: "ord-9001", quantity: 1, sku: "WIDGET-42" },
    policy: { mode: "no_approval_required", fault_mode: "none" },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: { lost_ack_attempts: [1] },
  },
  {
    schema_version: "1.0",
    scenario_id: "timeout-retry",
    title: "Timeout and blind retry on webhook",
    identity: { namespace: "webhooks", operation_id: "op-hook-202" },
    actor: "agent-notifier",
    action: "send_webhook",
    target: "billing-endpoint",
    payload: { event: "invoice.paid", invoice_id: "inv-42" },
    policy: { mode: "no_approval_required", fault_mode: "none" },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: { lost_ack_attempts: [1] },
  },
  {
    schema_version: "1.0",
    scenario_id: "gov-single-use-lost-ack",
    title: "Single-use approval with lost acknowledgement",
    identity: { namespace: "treasury", operation_id: "op-wire-303" },
    actor: "agent-treasury",
    action: "wire_transfer",
    target: "bank-gateway",
    payload: { destination: "acct-999", amount_cents: 50000, currency: "USD" },
    policy: { mode: "single_use_approval", fault_mode: "none" },
    retry: { max_attempts: 2, retry_on_unknown: true },
    failure: { lost_ack_attempts: [1] },
  },
];

const worker = new Worker(new URL("./workers/simulation.worker.js", import.meta.url), {
  type: "module",
});

const scenarioSelect = document.getElementById("scenario-select");
const strategySelect = document.getElementById("strategy-select");
const policySelect = document.getElementById("policy-select");
const faultSelect = document.getElementById("fault-select");
const retrySelect = document.getElementById("retry-select");
const runBtn = document.getElementById("run-btn");
const compareBtn = document.getElementById("compare-btn");
const cancelBtn = document.getElementById("cancel-btn");
const importInput = document.getElementById("import-input");
const exportScenarioBtn = document.getElementById("export-scenario-btn");
const themeToggleBtn = document.getElementById("theme-toggle");
const menuToggleBtn = document.getElementById("menu-toggle");
const primaryNavEl = document.getElementById("primary-nav");
const visualStageEl = document.getElementById("visual-stage");
const stageWorkerEl = document.getElementById("stage-worker");
const stageChannelEl = document.getElementById("stage-channel");
const stageReceiverEl = document.getElementById("stage-receiver");

const statusBanner = document.getElementById("status-banner");
const plainHeadlineEl = document.getElementById("plain-headline");
const plainHeadlineTitleEl = document.getElementById("plain-headline-title");
const plainHeadlineBodyEl = document.getElementById("plain-headline-body");
const chapterBadgeEl = document.getElementById("chapter-badge");
const chapterTitleEl = document.getElementById("chapter-title");
const chapterDescEl = document.getElementById("chapter-desc");
const chapterPrevBtn = document.getElementById("chapter-prev");
const chapterRunBtn = document.getElementById("chapter-run");
const chapterNextBtn = document.getElementById("chapter-next");
const chapterOutcomeEl = document.getElementById("chapter-outcome");
const summaryCards = document.getElementById("summary-cards");
const comparisonWrap = document.getElementById("comparison-wrap");
const comparisonBody = document.getElementById("comparison-body");
const workerKnowledgeEl = document.getElementById("worker-knowledge");
const receiverTruthEl = document.getElementById("receiver-truth");
const traceFirstBtn = document.getElementById("trace-first");
const tracePrevBtn = document.getElementById("trace-prev");
const traceNextBtn = document.getElementById("trace-next");
const traceLastBtn = document.getElementById("trace-last");
const traceCounterEl = document.getElementById("trace-counter");
const traceDetailEl = document.getElementById("trace-detail");
const invariantsListEl = document.getElementById("invariants-list");
const witnessActionsEl = document.getElementById("witness-actions");
const downloadWitnessBtn = document.getElementById("download-witness-btn");
const reproCmdEl = document.getElementById("repro-cmd");

const scenarios = [...BUILTIN_SCENARIOS];
let activeRequestId = 0;
let pendingRequest = null;
let currentResult = null;
let currentTraceIndex = 0;

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  const isDark = theme === "dark";
  themeToggleBtn.setAttribute("aria-pressed", String(isDark));
  themeToggleBtn.textContent = isDark ? "Light theme" : "Dark theme";
}

themeToggleBtn.addEventListener("click", () => {
  const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  setTheme(current === "dark" ? "light" : "dark");
});

menuToggleBtn?.addEventListener("click", () => {
  const isOpen = primaryNavEl.classList.toggle("open");
  menuToggleBtn.setAttribute("aria-expanded", String(isOpen));
});

function populateScenarios(selectedId) {
  scenarioSelect.textContent = "";
  for (const item of scenarios) {
    const opt = document.createElement("option");
    opt.value = item.scenario_id;
    opt.textContent = `${item.scenario_id} — ${item.title || item.description || "Scenario"}`;
    if (item.scenario_id === selectedId) {
      opt.selected = true;
    }
    scenarioSelect.appendChild(opt);
  }
}

const POLICY_MODE_MAP = {
  P0: "no_approval_required",
  P1: "scoped_approval",
  P2: "single_use_approval",
};

function getSelectedScenario() {
  const base = scenarios.find((s) => s.scenario_id === scenarioSelect.value) || scenarios[0];
  const clone = JSON.parse(JSON.stringify(base));
  clone.policy = {
    ...(clone.policy || {}),
    mode: POLICY_MODE_MAP[policySelect.value] || "no_approval_required",
    fault_mode: faultSelect.value || "none",
  };
  clone.retry = {
    ...(clone.retry || {}),
    max_attempts: Number(retrySelect?.value || 2),
    retry_on_unknown: true,
  };
  return clone;
}

function setStatus(message, tone = "ok") {
  statusBanner.textContent = message;
  statusBanner.setAttribute("data-tone", tone);
}

function setBusy(busy) {
  runBtn.disabled = busy;
  compareBtn.disabled = busy;
  cancelBtn.disabled = !busy;
}

function renderSummary(result) {
  summaryCards.textContent = "";
  const primaryWitness = result.witnesses?.[0] || result.witness || null;
  const metrics = [
    ["Strategy", result.strategy],
    ["Policy", result.authorization_policy || policySelect.value],
    ["Effects", String(result.receiver_ground_truth?.committed_effects?.length ?? 0)],
    ["Ambiguous", String(result.worker_knowledge?.ambiguous_attempts ?? 0)],
    ["Witness ID", String(primaryWitness?.witness_id ?? "n/a").slice(0, 12)],
  ];
  for (const [label, value] of metrics) {
    const card = document.createElement("div");
    card.className = "metric-card";
    const l = document.createElement("div");
    l.className = "metric-label";
    l.textContent = label;
    const v = document.createElement("div");
    v.className = "metric-value";
    v.textContent = value;
    card.append(l, v);
    summaryCards.appendChild(card);
  }
}

function renderTrace() {
  const trace = currentResult?.trace || [];
  if (trace.length === 0) {
    traceCounterEl.textContent = "0 / 0";
    traceDetailEl.textContent = "No trace events recorded.";
    traceFirstBtn.disabled = true;
    tracePrevBtn.disabled = true;
    traceNextBtn.disabled = true;
    traceLastBtn.disabled = true;
    return;
  }
  currentTraceIndex = Math.max(0, Math.min(currentTraceIndex, trace.length - 1));
  traceCounterEl.textContent = `${currentTraceIndex + 1} / ${trace.length}`;
  traceDetailEl.textContent = JSON.stringify(trace[currentTraceIndex], null, 2);
  traceFirstBtn.disabled = currentTraceIndex === 0;
  tracePrevBtn.disabled = currentTraceIndex === 0;
  traceNextBtn.disabled = currentTraceIndex >= trace.length - 1;
  traceLastBtn.disabled = currentTraceIndex >= trace.length - 1;
}

function renderInvariants(invariants) {
  invariantsListEl.textContent = "";
  for (const inv of invariants || []) {
    const li = document.createElement("li");
    li.className = "invariant-item";
    const left = document.createElement("span");
    left.textContent = `${inv.invariant_id} — ${inv.name || ""}`;
    const badge = document.createElement("span");
    const status = String(inv.status || "UNKNOWN");
    badge.className = `badge ${status === "SATISFIED" ? "badge-ok" : status === "VIOLATED" ? "badge-bad" : "badge-warn"}`;
    badge.textContent = status;
    li.append(left, badge);
    invariantsListEl.appendChild(li);
  }
}

function renderSingleResult(result) {
  currentResult = result;
  currentTraceIndex = 0;
  comparisonWrap.classList.add("hidden");
  renderSummary(result);
  const effects = result.receiver_ground_truth?.committed_effects?.length ?? 0;
  const ambiguous = result.worker_knowledge?.ambiguous_attempts ?? 0;
  if (plainHeadlineEl && plainHeadlineTitleEl && plainHeadlineBodyEl) {
    plainHeadlineEl.classList.remove("hidden");
    if (effects > 1) {
      plainHeadlineTitleEl.textContent = `The action happened ${effects} times.`;
      plainHeadlineBodyEl.textContent = "A retry ran without receiver deduplication, creating duplicate side effects.";
    } else if (effects === 1 && ambiguous > 0) {
      plainHeadlineTitleEl.textContent = "The action happened once, safely.";
      plainHeadlineBodyEl.textContent = "Even though confirmation was lost, the retry did not duplicate the side effect.";
    } else if (effects === 1) {
      plainHeadlineTitleEl.textContent = "The action happened once.";
      plainHeadlineBodyEl.textContent = "Everything completed normally without duplicate side effects.";
    } else {
      plainHeadlineTitleEl.textContent = "No action was committed.";
      plainHeadlineBodyEl.textContent = "The operation was blocked or did not commit a side effect.";
    }
  }
  if (visualStageEl && stageWorkerEl && stageChannelEl && stageReceiverEl) {
    visualStageEl.classList.remove("hidden");
    stageWorkerEl.textContent = `${result.worker_knowledge?.final_outcome || "unknown"} (${ambiguous} ambiguous)`;
    stageChannelEl.textContent = `${result.strategy} · ${result.trace?.length || 0} events`;
    stageReceiverEl.textContent = `${effects} committed effect${effects === 1 ? "" : "s"}`;
  }
  workerKnowledgeEl.textContent = JSON.stringify(result.worker_knowledge || {}, null, 2);
  receiverTruthEl.textContent = JSON.stringify(result.receiver_ground_truth || {}, null, 2);
  renderTrace();
  renderInvariants(result.invariants || []);
  const primaryWitness = result.witnesses?.[0] || result.witness || null;
  if (primaryWitness) {
    witnessActionsEl.classList.remove("hidden");
    const fileName = `witness-${result.scenario_id}-${result.strategy}.json`;
    const jsonText = JSON.stringify(primaryWitness, null, 2);
    downloadWitnessBtn.href = `data:application/json;charset=utf-8,${encodeURIComponent(jsonText)}`;
    downloadWitnessBtn.download = fileName;
    reproCmdEl.textContent = `python3 -m retrywitness inspect ${fileName}\npython3 -m retrywitness replay ${fileName}`;
  } else {
    witnessActionsEl.classList.add("hidden");
  }
}

function renderComparison(results) {
  comparisonWrap.classList.remove("hidden");
  comparisonBody.textContent = "";
  for (const res of results) {
    const tr = document.createElement("tr");
    const violated = (res.invariants || [])
      .filter((i) => i.status === "VIOLATED")
      .map((i) => i.invariant_id)
      .join(", ") || "None";
    const cells = [
      res.strategy,
      String(res.receiver_ground_truth?.committed_effects?.length ?? 0),
      String(res.worker_knowledge?.ambiguous_attempts ?? 0),
      violated,
    ];
    for (const text of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    }
    comparisonBody.appendChild(tr);
  }
  if (results.length > 0) {
    renderSingleResult(results[0]);
    comparisonWrap.classList.remove("hidden");
  }
}

function postWorkerRequest(payload) {
  activeRequestId += 1;
  const requestId = String(activeRequestId);
  pendingRequest = requestId;
  setBusy(true);
  setStatus("Running simulation in Web Worker...", "warn");
  worker.postMessage({ ...payload, request_id: requestId });
}

worker.addEventListener("error", (err) => {
  pendingRequest = null;
  setBusy(false);
  setStatus(`Worker error: ${err.message || "Unknown worker error"}`, "bad");
});

worker.addEventListener("message", (event) => {
  const data = event.data;
  if (!data || data.request_id !== pendingRequest) {
    return;
  }
  pendingRequest = null;
  setBusy(false);

  if (data.status !== "ok") {
    const errMsg = typeof data.error === "string" ? data.error : data.error?.message || "Unknown error";
    setStatus(`Simulation error (${data.status}): ${errMsg}`, "bad");
    return;
  }

  if (data.type === "compare" || Array.isArray(data.results)) {
    renderComparison(data.results || []);
    setStatus("Strategy comparison complete.", "ok");
  } else {
    renderSingleResult(data.result);
    setStatus(`Simulation complete for ${data.result.strategy}.`, "ok");
  }
});

runBtn.addEventListener("click", () => {
  postWorkerRequest({
    type: "run",
    scenario: getSelectedScenario(),
    strategy: strategySelect.value,
    options: {},
  });
});

compareBtn.addEventListener("click", () => {
  postWorkerRequest({
    type: "compare",
    scenario: getSelectedScenario(),
    strategies: ["S1", "S2", "S3", "S4"],
    options: {},
  });
});

cancelBtn.addEventListener("click", () => {
  if (pendingRequest !== null) {
    pendingRequest = null;
    setBusy(false);
    setStatus("Simulation cancelled.", "warn");
  }
});

traceFirstBtn.addEventListener("click", () => {
  currentTraceIndex = 0;
  renderTrace();
});
tracePrevBtn.addEventListener("click", () => {
  currentTraceIndex -= 1;
  renderTrace();
});
traceNextBtn.addEventListener("click", () => {
  currentTraceIndex += 1;
  renderTrace();
});
traceLastBtn.addEventListener("click", () => {
  currentTraceIndex = (currentResult?.trace?.length || 1) - 1;
  renderTrace();
});



exportScenarioBtn.addEventListener("click", () => {
  const scenario = getSelectedScenario();
  const blob = new Blob([JSON.stringify(scenario, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${scenario.scenario_id}.json`;
  a.click();
  URL.revokeObjectURL(url);
});

importInput.addEventListener("change", async (event) => {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const text = await file.text();
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed !== "object" || typeof parsed.scenario_id !== "string") {
      throw new Error("Scenario JSON must include a string scenario_id.");
    }
    const existingIdx = scenarios.findIndex((s) => s.scenario_id === parsed.scenario_id);
    if (existingIdx >= 0) {
      scenarios[existingIdx] = parsed;
    } else {
      scenarios.push(parsed);
    }
    populateScenarios(parsed.scenario_id);
    setStatus(`Imported scenario ${parsed.scenario_id}.`, "ok");
  } catch (err) {
    setStatus(`Invalid scenario JSON: ${err.message}`, "bad");
  } finally {
    importInput.value = "";
  }
});

const CHAPTERS = [
  { title: "Everything works", desc: "Send a request, watch the action happen once, and watch the confirmation arrive safely.", scenarioId: "lost-ack", strategy: "S4", policy: "P0", fault: "none" },
  { title: "Something goes wrong", desc: "The action succeeds, but the confirmation is lost before the worker sees it.", scenarioId: "lost-ack", strategy: "S1", policy: "P0", fault: "none" },
  { title: "Try again", desc: "Retrying blindly with S1 causes the same action to happen twice.", scenarioId: "lost-ack", strategy: "S1", policy: "P0", fault: "none" },
  { title: "Make it safer", desc: "Switch to S4 (atomic receiver deduplication) so the retry returns the existing result.", scenarioId: "lost-ack", strategy: "S4", policy: "P0", fault: "none" },
  { title: "What if permission changes?", desc: "Test single-use approval (P2) with an intentional validation-only fault.", scenarioId: "gov-single-use-lost-ack", strategy: "S1", policy: "P2", fault: "validation_only" },
  { title: "Prove what happened", desc: "Download the witness JSON and replay it locally with the Python CLI.", scenarioId: "lost-ack", strategy: "S1", policy: "P0", fault: "none" },
];
let chapterIdx = 0;

function renderChapter() {
  if (!chapterBadgeEl) return;
  const ch = CHAPTERS[chapterIdx];
  chapterBadgeEl.textContent = `Chapter ${chapterIdx + 1} of ${CHAPTERS.length}`;
  chapterTitleEl.textContent = ch.title;
  chapterDescEl.textContent = ch.desc;
  chapterPrevBtn.disabled = chapterIdx === 0;
  chapterNextBtn.disabled = chapterIdx >= CHAPTERS.length - 1;
}

chapterPrevBtn?.addEventListener("click", () => {
  if (chapterIdx > 0) { chapterIdx -= 1; renderChapter(); }
});
chapterNextBtn?.addEventListener("click", () => {
  if (chapterIdx < CHAPTERS.length - 1) { chapterIdx += 1; renderChapter(); }
});
chapterRunBtn?.addEventListener("click", () => {
  const ch = CHAPTERS[chapterIdx];
  scenarioSelect.value = ch.scenarioId;
  strategySelect.value = ch.strategy;
  policySelect.value = ch.policy;
  faultSelect.value = ch.fault;
  runBtn.click();
  if (chapterOutcomeEl) {
    chapterOutcomeEl.classList.remove("hidden");
    chapterOutcomeEl.textContent = `Running "${ch.title}" in the live playground below...`;
  }
});

populateScenarios(scenarios[0]?.scenario_id);
setTheme("light");
renderChapter();

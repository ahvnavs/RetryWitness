/**
 * Browser-native deterministic discrete-event simulation engine for RetryWitness.
 * Matches Python `retrywitness/engine.py` semantics version 0.3.0.
 */

import { canonicalDigest } from "./canonical.js";

export const ENGINE_SEMANTICS_VERSION = "0.3.0";
export const WITNESS_SCHEMA_VERSION = "1.0";
export const REPORT_SCHEMA_VERSION = "1.0";

const EVENT_PRIORITIES = {
  WORKER_RESTART: 0,
  RECEIVER_RESTART: 0,
  WORKER_CRASH: 1,
  RECEIVER_CRASH: 1,
  APPROVAL_REVOKE: 1,
  DISPATCH_REQUEST: 2,
  DELIVER_REQUEST: 3,
  S3_PERSIST_DEDUP: 4,
  DELIVER_ACK: 5,
  S2_PERSIST_RECEIPT: 6,
  ATTEMPT_TIMEOUT: 7,
};

export const KNOWN_INVARIANT_IDS = new Set([
  "at_most_once_side_effect",
  "immutable_identity_binding",
  "namespace_isolation",
  "bounded_retry",
  "observation_consistency",
  "atomic_state_consistency",
  "authorized_effect_commitment",
  "approval_binding_integrity",
  "approval_lifecycle_integrity",
  "single_use_approval_integrity",
  "result_access_authorization",
]);

class EventScheduler {
  constructor(maxScheduled = 1000, maxProcessed = 2000, maxTicks = 1000) {
    this.queue = [];
    this.seq = 0;
    this.currentTick = 0;
    this.processedCount = 0;
    this.maxScheduled = maxScheduled;
    this.maxProcessed = maxProcessed;
    this.maxTicks = maxTicks;
    this.limitReached = null;
  }

  schedule(tick, eventType, target, identity, opts = {}) {
    if (typeof tick !== "number" || !Number.isInteger(tick) || tick < 0) {
      throw new Error(`Invalid tick: ${tick}`);
    }
    if (tick < this.currentTick) {
      throw new Error(`Cannot schedule ${eventType} into past`);
    }
    if (tick > this.maxTicks) {
      this.limitReached = `max_ticks (${this.maxTicks}) exceeded`;
      throw new Error(this.limitReached);
    }
    if (!(eventType in EVENT_PRIORITIES)) {
      throw new Error(`Unknown event_type: ${eventType}`);
    }
    if (this.queue.length >= this.maxScheduled) {
      this.limitReached = `max_scheduled_events (${this.maxScheduled}) exceeded`;
      throw new Error(this.limitReached);
    }
    this.seq += 1;
    this.queue.push({
      tick,
      priority: EVENT_PRIORITIES[eventType],
      seq: this.seq,
      event_type: eventType,
      target,
      identity,
      attempt_id: opts.attempt_id ?? null,
      target_generation: opts.target_generation ?? null,
      payload: opts.payload ?? {},
    });
    this.queue.sort((a, b) => a.tick - b.tick || a.priority - b.priority || a.seq - b.seq);
  }

  popNext() {
    if (this.queue.length === 0) return null;
    if (this.processedCount >= this.maxProcessed) {
      this.limitReached = `max_processed_events (${this.maxProcessed}) exceeded`;
      return null;
    }
    const ev = this.queue.shift();
    this.currentTick = ev.tick;
    this.processedCount += 1;
    return ev;
  }
}

export async function runSimulation(scenario, strategy, options = {}) {
  const timeoutTicks = options.timeout_ticks ?? 4;
  const payloadDigest = await canonicalDigest(scenario.payload);
  const req = {
    identity: { ...scenario.identity },
    actor: scenario.actor,
    action: scenario.action,
    target: scenario.target,
    payload_digest: payloadDigest,
  };

  const rules = [...(scenario.failure?.failure_rules ?? [])];
  for (const r of rules) {
    if (r.fault_type === "receiver_crash_after_effect_before_dedup" && strategy === "S4") {
      throw new Error("UnsupportedContractError: receiver_crash_after_effect_before_dedup impossible under S4");
    }
  }
  for (const attNum of scenario.failure?.lost_ack_attempts ?? []) {
    rules.push({ fault_type: "ack_lost", attempt_number: attNum });
  }

  const scheduler = new EventScheduler();
  const receiver = {
    alive: true,
    generation: 1,
    committed_effects: [],
    dedup_records: new Map(),
    effect_seq: 0,
  };
  const workers = new Map();
  const trace = [];
  const attempts = new Map();
  const attemptOrder = [];
  let seq = 0;
  let attemptSeq = 0;

  const dispatches = options.concurrent_workers
    ? [
        ["w1", 1, req],
        ["w2", 1, req],
      ]
    : [["w1", 1, req]];

  for (const [wid, tick, r] of dispatches) {
    if (!workers.has(wid)) {
      workers.set(wid, {
        worker_id: wid,
        alive: true,
        generation: 1,
        volatile_in_flight: new Map(),
        durable_receipts: new Map(),
      });
    }
    scheduler.schedule(tick, "DISPATCH_REQUEST", wid, r.identity, {
      target_generation: workers.get(wid).generation,
      payload: { request: r, attempt_number: 1 },
    });
  }

  const policy = scenario.policy ?? { require_approval: false };
  const policyMode = policy.mode ?? "no_approval_required";
  const faultMode = policy.fault_mode ?? "none";
  const resultAccessActors = policy.result_access_actors ?? null;
  const approvals = new Map();
  for (const a of policy.approvals ?? []) {
    approvals.set(a.approval_id, {
      approval: a,
      revoked_at_tick: null,
      consumed_at_tick: null,
      consumed_effect_id: null,
    });
  }
  for (const rev of policy.revocations ?? []) {
    scheduler.schedule(rev.tick, "APPROVAL_REVOKE", "policy", req.identity, {
      payload: { approval_id: rev.approval_id },
    });
  }

  function emit(eventType, component, identity, attemptId = null, details = {}) {
    seq += 1;
    trace.push({
      seq,
      tick: scheduler.currentTick,
      event_type: eventType,
      component,
      identity: { ...identity },
      attempt_id: attemptId,
      details: { ...details },
    });
  }

  function matchRule(faultType, attNum, wid) {
    return (
      rules.find(
        (r) => r.fault_type === faultType && (r.attempt_number ?? 1) === attNum && (!r.worker_id || r.worker_id === wid)
      ) ?? null
    );
  }

  function evalExecuteNew(r, tick, isCommitBoundary) {
    if (policyMode === "no_approval_required") {
      return { allowed: true, reason_code: "approval_not_required", approval_id: null };
    }
    const st = Array.from(approvals.values()).find(
      (s) => s.approval.namespace === r.identity.namespace && s.approval.operation_id === r.identity.operation_id
    ) ?? approvals.values().next().value;
    if (isCommitBoundary && faultMode === "validation_only") {
      return { allowed: true, reason_code: "authorized_faulty_validation_only", approval_id: st?.approval.approval_id ?? null };
    }
    if (!st) return { allowed: false, reason_code: "approval_missing", approval_id: null };
    const a = st.approval;
    if (
      faultMode !== "missing_binding_validation" &&
      (a.namespace !== r.identity.namespace ||
        a.operation_id !== r.identity.operation_id ||
        a.actor !== r.actor ||
        a.action !== r.action ||
        a.target !== r.target ||
        a.payload_digest !== r.payload_digest)
    ) {
      return { allowed: false, reason_code: "approval_binding_mismatch", approval_id: a.approval_id };
    }
    if (st.consumed_at_tick !== null) return { allowed: false, reason_code: "approval_consumed", approval_id: a.approval_id };
    if (st.revoked_at_tick !== null && tick >= st.revoked_at_tick) return { allowed: false, reason_code: "approval_revoked", approval_id: a.approval_id };
    if (tick < a.valid_from_tick) return { allowed: false, reason_code: "approval_not_yet_valid", approval_id: a.approval_id };
    if (tick >= a.expires_at_tick) return { allowed: false, reason_code: "approval_expired", approval_id: a.approval_id };
    return { allowed: true, reason_code: "authorized", approval_id: a.approval_id };
  }

  function evalReadExisting(r) {
    if (resultAccessActors === null) {
      if (policyMode === "no_approval_required") return { allowed: true, reason_code: "approval_not_required" };
      const st = Array.from(approvals.values()).find(
        (s) => s.approval.namespace === r.identity.namespace && s.approval.operation_id === r.identity.operation_id
      );
      if (st && st.approval.actor === r.actor) return { allowed: true, reason_code: "authorized" };
      return { allowed: false, reason_code: "result_access_denied" };
    }
    return resultAccessActors.includes(r.actor)
      ? { allowed: true, reason_code: "authorized" }
      : { allowed: false, reason_code: "result_access_denied" };
  }

  function scheduleAck(t, attId, r, attNum, wid, wGen, resp) {
    if (matchRule("ack_lost", attNum, wid)) {
      emit("acknowledgement_lost", "network", r.identity, attId);
      return;
    }
    const dRule = matchRule("ack_delayed", attNum, wid);
    const delay = 1 + (dRule?.delay_ticks ?? 0);
    scheduler.schedule(t + delay, "DELIVER_ACK", wid, r.identity, {
      attempt_id: attId,
      target_generation: wGen,
      payload: { request: r, resp, attempt_number: attNum },
    });
  }

  let finalOutcome = "none";
  let ev;
  while ((ev = scheduler.popNext()) !== null) {
    const t = ev.tick;
    if (ev.event_type === "APPROVAL_REVOKE") {
      const st = approvals.get(ev.payload.approval_id);
      if (st && st.revoked_at_tick === null) {
        st.revoked_at_tick = t;
        emit("approval_revoked", "policy", ev.identity, null, { approval_id: ev.payload.approval_id });
      }
      continue;
    }
    if (ev.event_type === "WORKER_RESTART") {
      const w = workers.get(ev.target);
      w.alive = true;
      w.generation += 1;
      emit("worker_restarted", ev.target, ev.identity, null, { generation: w.generation });
      continue;
    }
    if (ev.event_type === "RECEIVER_RESTART") {
      receiver.alive = true;
      receiver.generation += 1;
      emit("receiver_restarted", "receiver", ev.identity, null, { generation: receiver.generation });
      continue;
    }
    if (ev.event_type === "DISPATCH_REQUEST") {
      const w = workers.get(ev.target);
      if (!w.alive || (ev.target_generation !== null && ev.target_generation !== w.generation)) {
        emit("stale_event_ignored", ev.target, ev.identity, ev.attempt_id);
        continue;
      }
      const r = ev.payload.request;
      const attNum = ev.payload.attempt_number;
      if (strategy === "S2") {
        const key = `${r.identity.namespace}:${r.identity.operation_id}`;
        const rec = w.durable_receipts.get(key);
        if (rec) {
          const rd = evalReadExisting(r);
          if (!rd.allowed) {
            emit("result_access_denied", w.worker_id, r.identity, null, { reason_code: rd.reason_code, actor: r.actor });
            finalOutcome = "acked_rejected";
            continue;
          }
          emit("worker_receipt_hit", w.worker_id, r.identity, null, { effect_id: rec.effect_id, actor: r.actor });
          finalOutcome = "acked_success";
          continue;
        }
      }
      if (!(attNum > 1 && (strategy === "S3" || strategy === "S4"))) {
        const prelim = evalExecuteNew(r, t, false);
        if (!prelim.allowed) {
          emit("preliminary_authz_denied", w.worker_id, r.identity, null, { reason_code: prelim.reason_code });
          finalOutcome = "acked_rejected";
          continue;
        }
      }
      attemptSeq += 1;
      const attId = `att-${String(attemptSeq).padStart(4, "0")}`;
      attemptOrder.push(attId);
      attempts.set(attId, { attempt_id: attId, attempt_number: attNum, observed_outcome: "none", result_effect_id: null, rejection_code: null });
      w.volatile_in_flight.set(attId, r.identity);
      emit("attempt_started", w.worker_id, r.identity, attId, { attempt_number: attNum });
      emit("request_dispatched", w.worker_id, r.identity, attId);

      if (matchRule("request_lost", attNum, w.worker_id)) {
        emit("request_lost", "network", r.identity, attId);
        scheduler.schedule(t + timeoutTicks, "ATTEMPT_TIMEOUT", w.worker_id, r.identity, {
          attempt_id: attId,
          target_generation: w.generation,
          payload: { request: r, attempt_number: attNum },
        });
        continue;
      }
      scheduler.schedule(t + 1, "DELIVER_REQUEST", "receiver", r.identity, {
        attempt_id: attId,
        target_generation: receiver.generation,
        payload: { request: r, attempt_number: attNum, worker_id: w.worker_id, worker_gen: w.generation },
      });
      scheduler.schedule(t + timeoutTicks, "ATTEMPT_TIMEOUT", w.worker_id, r.identity, {
        attempt_id: attId,
        target_generation: w.generation,
        payload: { request: r, attempt_number: attNum },
      });
      continue;
    }
    if (ev.event_type === "DELIVER_REQUEST") {
      const { request: r, attempt_number: attNum, worker_id: wid, worker_gen: wGen } = ev.payload;
      if (!receiver.alive) {
        emit("receiver_unavailable", "receiver", r.identity, ev.attempt_id);
        continue;
      }
      const key = `${r.identity.namespace}:${r.identity.operation_id}`;
      let resp;
      if ((strategy === "S3" || strategy === "S4") && receiver.dedup_records.has(key)) {
        const ex = receiver.dedup_records.get(key);
        if (ex.actor !== r.actor || ex.action !== r.action || ex.target !== r.target || ex.payload_digest !== r.payload_digest) {
          resp = { accepted: false, effect_id: null, deduplicated: false, rejection_code: "IDENTITY_CONFLICT", pending_s3_dedup: false };
          emit("identity_conflict_rejected", "receiver", r.identity, ev.attempt_id, { rejection_code: "IDENTITY_CONFLICT" });
        } else {
          const rd = evalReadExisting(r);
          if (!rd.allowed) {
            emit("result_access_denied", "receiver", r.identity, ev.attempt_id, { reason_code: rd.reason_code });
            resp = { accepted: false, effect_id: null, deduplicated: false, rejection_code: rd.reason_code, pending_s3_dedup: false };
          } else {
            emit("existing_result_returned", "receiver", r.identity, ev.attempt_id, { effect_id: ex.effect_id, actor: r.actor });
            resp = { accepted: true, effect_id: ex.effect_id, deduplicated: true, rejection_code: null, pending_s3_dedup: false };
          }
        }
      } else {
        const cDec = evalExecuteNew(r, t, true);
        if (!cDec.allowed) {
          emit("commit_authz_denied", "receiver", r.identity, ev.attempt_id, { reason_code: cDec.reason_code });
          resp = { accepted: false, effect_id: null, deduplicated: false, rejection_code: cDec.reason_code, pending_s3_dedup: false };
        } else {
          receiver.effect_seq += 1;
          const effId = `eff-${String(receiver.effect_seq).padStart(4, "0")}`;
          receiver.committed_effects.push({
            effect_id: effId,
            identity: { ...r.identity },
            actor: r.actor,
            action: r.action,
            target: r.target,
            payload_digest: r.payload_digest,
            committed_at_tick: t,
          });
          if (strategy === "S4") {
            receiver.dedup_records.set(key, { identity: { ...r.identity }, actor: r.actor, action: r.action, target: r.target, payload_digest: r.payload_digest, effect_id: effId });
          }
          if (policyMode === "single_use_approval" && cDec.approval_id) {
            const st = approvals.get(cDec.approval_id);
            if (st && st.consumed_at_tick === null) {
              st.consumed_at_tick = t;
              st.consumed_effect_id = effId;
            }
          }
          emit("receiver_effect_committed", "receiver", r.identity, ev.attempt_id, { effect_id: effId, approval_id: cDec.approval_id });
          resp = { accepted: true, effect_id: effId, deduplicated: false, rejection_code: null, pending_s3_dedup: strategy === "S3" };
        }
      }
      if (resp.pending_s3_dedup) {
        const cr = matchRule("receiver_crash_after_effect_before_dedup", attNum, wid);
        if (cr) {
          receiver.alive = false;
          emit("receiver_crashed", "receiver", r.identity, ev.attempt_id, { phase: "after_effect_before_dedup" });
          scheduler.schedule(t + (cr.restart_after_ticks ?? 2), "RECEIVER_RESTART", "receiver", r.identity);
          continue;
        }
        scheduler.schedule(t + 1, "S3_PERSIST_DEDUP", "receiver", r.identity, {
          attempt_id: ev.attempt_id,
          target_generation: receiver.generation,
          payload: { request: r, effect_id: resp.effect_id, attempt_number: attNum, worker_id: wid, worker_gen: wGen, resp },
        });
        continue;
      }
      scheduleAck(t, ev.attempt_id, r, attNum, wid, wGen, resp);
      continue;
    }
    if (ev.event_type === "S3_PERSIST_DEDUP") {
      if (!receiver.alive || (ev.target_generation !== null && ev.target_generation !== receiver.generation)) {
        emit("stale_event_ignored", "receiver", ev.identity, ev.attempt_id);
        continue;
      }
      const { request: r, effect_id: effId, attempt_number: attNum, worker_id: wid, worker_gen: wGen, resp } = ev.payload;
      const key = `${r.identity.namespace}:${r.identity.operation_id}`;
      if (!receiver.dedup_records.has(key)) {
        receiver.dedup_records.set(key, { identity: { ...r.identity }, actor: r.actor, action: r.action, target: r.target, payload_digest: r.payload_digest, effect_id: effId });
        emit("s3_dedup_persisted", "receiver", r.identity, ev.attempt_id, { effect_id: effId });
      } else {
        emit("s3_dedup_record_conflict", "receiver", r.identity, ev.attempt_id, { effect_id: effId });
      }
      scheduleAck(t, ev.attempt_id, r, attNum, wid, wGen, resp);
      continue;
    }
    if (ev.event_type === "DELIVER_ACK") {
      const w = workers.get(ev.target);
      if (!w.alive || (ev.target_generation !== null && ev.target_generation !== w.generation)) {
        emit("stale_ack_ignored", w.worker_id, ev.identity, ev.attempt_id);
        continue;
      }
      const { request: r, resp, attempt_number: attNum } = ev.payload;
      emit("acknowledgement_delivered", "network", r.identity, ev.attempt_id);
      const observed = resp.accepted ? "acked_success" : "acked_rejected";
      attempts.set(ev.attempt_id, { attempt_id: ev.attempt_id, attempt_number: attNum, observed_outcome: observed, result_effect_id: resp.effect_id, rejection_code: resp.rejection_code });
      w.volatile_in_flight.delete(ev.attempt_id);
      finalOutcome = observed;
      if (strategy === "S2" && resp.accepted && resp.effect_id) {
        const key = `${r.identity.namespace}:${r.identity.operation_id}`;
        w.durable_receipts.set(key, { identity: { ...r.identity }, actor: r.actor, action: r.action, target: r.target, payload_digest: r.payload_digest, effect_id: resp.effect_id });
        emit("worker_receipt_persisted", w.worker_id, r.identity, ev.attempt_id, { effect_id: resp.effect_id });
      }
      continue;
    }
    if (ev.event_type === "ATTEMPT_TIMEOUT") {
      const w = workers.get(ev.target);
      if (!w.alive || (ev.target_generation !== null && ev.target_generation !== w.generation)) continue;
      if (!w.volatile_in_flight.has(ev.attempt_id)) continue;
      w.volatile_in_flight.delete(ev.attempt_id);
      const { request: r, attempt_number: attNum } = ev.payload;
      emit("unknown_outcome_observed", w.worker_id, r.identity, ev.attempt_id);
      attempts.set(ev.attempt_id, { attempt_id: ev.attempt_id, attempt_number: attNum, observed_outcome: "timeout_unknown", result_effect_id: null, rejection_code: null });
      finalOutcome = "timeout_unknown";
      if (attNum < scenario.retry.max_attempts && scenario.retry.retry_on_unknown) {
        emit("retry_scheduled", w.worker_id, r.identity, ev.attempt_id);
        scheduler.schedule(t + 1, "DISPATCH_REQUEST", w.worker_id, r.identity, {
          target_generation: w.generation,
          payload: { request: r, attempt_number: attNum + 1 },
        });
      } else if (attNum >= scenario.retry.max_attempts) {
        emit("retry_budget_exhausted", w.worker_id, r.identity, ev.attempt_id);
      }
    }
  }

  emit("run_completed", "engine", req.identity);
  const scenarioDigest = await canonicalDigest(scenario);
  const committed = receiver.committed_effects;
  const dedupRecs = Array.from(receiver.dedup_records.values());
  const attList = attemptOrder.map((id) => attempts.get(id));

  // Evaluate all 11 invariants from actual execution evidence
  const effCount = committed.filter((e) => e.identity.namespace === req.identity.namespace && e.identity.operation_id === req.identity.operation_id).length;
  const effIds = committed.map((e) => e.effect_id);

  // 1. at_most_once_side_effect
  const inv1Status = effCount > 1 ? "violated" : scheduler.limitReached ? "inconclusive" : "satisfied";
  const inv1 = {
    invariant_id: "at_most_once_side_effect",
    status: inv1Status,
    expected: "Committed effect count for operation identity <= 1",
    observed_effect_count: effCount,
    identity: { ...req.identity },
    evidence_effect_ids: effIds,
    explanation: inv1Status === "violated"
      ? `Observed ${effCount} committed effects (${effIds.join(", ")}) for ${req.identity.namespace}:${req.identity.operation_id}, exceeding the at-most-once bound.`
      : `Observed ${effCount} committed effect(s) for ${req.identity.namespace}:${req.identity.operation_id} in this finite simulation.`,
  };

  // 2. immutable_identity_binding
  const bindings = new Set(committed.map((e) => `${e.actor}|${e.action}|${e.target}|${e.payload_digest}`));
  const inv2 = {
    invariant_id: "immutable_identity_binding",
    status: strategy === "S1" ? "not_applicable" : bindings.size > 1 ? "violated" : "satisfied",
    expected: "Protected operation records preserve immutable request binding",
    observed_effect_count: committed.length,
    identity: { ...req.identity },
    evidence_effect_ids: effIds,
    explanation: strategy === "S1" ? "S1 has no durable identity protection." : "All committed effects and protected records share consistent bindings.",
  };

  // 3. namespace_isolation
  const effMap = new Map(committed.map((e) => [e.effect_id, e]));
  let nsViol = false;
  for (const rec of dedupRecs) {
    const ef = effMap.get(rec.effect_id);
    if (ef && ef.identity.namespace !== rec.identity.namespace) nsViol = true;
  }
  const inv3 = {
    invariant_id: "namespace_isolation",
    status: nsViol ? "violated" : "satisfied",
    expected: "Operations in distinct namespaces remain isolated",
    observed_effect_count: committed.length,
    identity: { ...req.identity },
    evidence_effect_ids: effIds,
    explanation: nsViol ? "Cross-namespace record reference detected." : "No cross-namespace record or effect collisions observed.",
  };

  // 4. bounded_retry
  const maxAtt = scenario.retry.max_attempts;
  const overIndiv = attList.some((a) => a.attempt_number > maxAtt);
  const inv4 = {
    invariant_id: "bounded_retry",
    status: overIndiv || attList.length > maxAtt * Math.max(1, workers.size) ? "violated" : "satisfied",
    expected: `Each worker's attempts <= ${maxAtt} (aggregate <= ${maxAtt * Math.max(1, workers.size)})`,
    observed_effect_count: attList.length,
    identity: { ...req.identity },
    evidence_effect_ids: [],
    explanation: `Observed ${attList.length} attempt(s) within per-worker budget ${maxAtt}.`,
  };

  // 5. observation_consistency
  const ackedAtts = new Set(trace.filter((ev) => ev.event_type === "acknowledgement_delivered" && ev.attempt_id).map((ev) => ev.attempt_id));
  const obsViol = attList.some((a) => a.observed_outcome === "acked_success" && !ackedAtts.has(a.attempt_id));
  const inv5 = {
    invariant_id: "observation_consistency",
    status: obsViol ? "violated" : "satisfied",
    expected: "Worker-observed outcomes are backed by delivery/receipt evidence",
    observed_effect_count: attList.length,
    identity: { ...req.identity },
    evidence_effect_ids: [],
    explanation: obsViol ? "Worker observed acked_success without delivery evidence." : "All worker-observed outcomes are consistent with trace evidence.",
  };

  // 6. atomic_state_consistency
  const inv6 = {
    invariant_id: "atomic_state_consistency",
    status: strategy !== "S4" ? "not_applicable" : committed.length === dedupRecs.length ? "satisfied" : "violated",
    expected: "Every S4 effect has a matching dedup record and vice versa",
    observed_effect_count: committed.length,
    identity: { ...req.identity },
    evidence_effect_ids: effIds,
    explanation: strategy !== "S4" ? `Strategy ${strategy} does not claim atomic effect+dedup commitment.` : "All S4 committed effects and deduplication records are 1-to-1 consistent.",
  };

  // 7-11. Governance invariants (G1-G5)
  const effToApp = new Map();
  for (const ev of trace) {
    if (ev.event_type === "receiver_effect_committed" && ev.details?.effect_id) {
      effToApp.set(ev.details.effect_id, ev.details.approval_id ?? null);
    }
  }
  let g1Viol = false, g2Viol = false, g3Viol = false;
  const appUses = new Map();
  if (policyMode !== "no_approval_required") {
    for (const ef of committed) {
      const aid = effToApp.get(ef.effect_id);
      if (!aid || !approvals.has(aid)) { g1Viol = true; continue; }
      appUses.set(aid, (appUses.get(aid) ?? 0) + 1);
      const st = approvals.get(aid);
      const a = st.approval;
      if (a.namespace !== ef.identity.namespace || a.operation_id !== ef.identity.operation_id || a.actor !== ef.actor || a.action !== ef.action || a.target !== ef.target || a.payload_digest !== ef.payload_digest) {
        g2Viol = true;
      }
      if (ef.committed_at_tick < a.valid_from_tick || ef.committed_at_tick >= a.expires_at_tick || (st.revoked_at_tick !== null && ef.committed_at_tick >= st.revoked_at_tick)) {
        g3Viol = true;
      }
    }
  }
  const g1 = { invariant_id: "authorized_effect_commitment", status: policyMode === "no_approval_required" ? "not_applicable" : (g1Viol || g2Viol || g3Viol) ? "violated" : "satisfied", expected: "Every committed effect has valid commit-time approval", observed_effect_count: committed.length, identity: { ...req.identity }, evidence_effect_ids: effIds, explanation: (g1Viol || g2Viol || g3Viol) ? "Unauthorized effect commitment detected." : "All committed effects had valid commit-time authorization." };
  const g2 = { invariant_id: "approval_binding_integrity", status: policyMode === "no_approval_required" ? "not_applicable" : g2Viol ? "violated" : "satisfied", expected: "Approvals only authorize matching bindings", observed_effect_count: committed.length, identity: { ...req.identity }, evidence_effect_ids: effIds, explanation: g2Viol ? "Approval binding mismatch on committed effect." : "All approval bindings match committed effects." };
  const g3 = { invariant_id: "approval_lifecycle_integrity", status: policyMode === "no_approval_required" ? "not_applicable" : g3Viol ? "violated" : "satisfied", expected: "Approvals are active at commit tick", observed_effect_count: committed.length, identity: { ...req.identity }, evidence_effect_ids: effIds, explanation: g3Viol ? "Effect committed under invalid/revoked/expired approval." : "All approvals were active at commit tick." };
  const g4Viol = Array.from(appUses.values()).some((c) => c > 1);
  const g4 = { invariant_id: "single_use_approval_integrity", status: policyMode !== "single_use_approval" ? "not_applicable" : g4Viol ? "violated" : "satisfied", expected: "Single-use approvals authorize at most one committed effect", observed_effect_count: committed.length, identity: { ...req.identity }, evidence_effect_ids: effIds, explanation: g4Viol ? "Single-use approval authorized multiple effects." : "Single-use approval authorized at most one effect." };

  const allowedActors = resultAccessActors !== null ? new Set(resultAccessActors) : new Set(Array.from(approvals.values()).map((s) => s.approval.actor));
  let g5Status = policyMode === "no_approval_required" && resultAccessActors === null ? "not_applicable" : "satisfied";
  if (g5Status !== "not_applicable") {
    for (const ev of trace) {
      if (ev.event_type === "existing_result_returned" || ev.event_type === "worker_receipt_hit") {
        const act = ev.details?.actor;
        const eid = ev.details?.effect_id;
        if (!act || !eid) { g5Status = "inconclusive"; break; }
        const ef = effMap.get(eid);
        if (!ef || ef.identity.namespace !== ev.identity.namespace || ef.identity.operation_id !== ev.identity.operation_id || !allowedActors.has(act)) {
          g5Status = "violated"; break;
        }
      }
    }
  }
  const g5 = { invariant_id: "result_access_authorization", status: g5Status, expected: "Protected result retrieval is authorized", observed_effect_count: committed.length, identity: { ...req.identity }, evidence_effect_ids: effIds, explanation: "Evaluated protected result retrieval events." };

  const invariants = [inv1, inv2, inv3, inv4, inv5, inv6, g1, g2, g3, g4, g5];

  const witnesses = [];
  for (const inv of invariants) {
    if (inv.status !== "violated") continue;
    const witnessBody = {
      schema_version: WITNESS_SCHEMA_VERSION,
      engine_semantics_version: ENGINE_SEMANTICS_VERSION,
      package_version: "0.1.0.dev0",
      mode: "simulation",
      scenario,
      scenario_digest: scenarioDigest,
      strategy,
      policy: scenario.policy,
      failure: scenario.failure,
      violated_invariant: inv,
      expected_behavior: inv.expected,
      observed_behavior: inv.explanation,
      committed_effects: committed,
      trace,
      reproduction: { command: `python -m retrywitness run ${scenario.scenario_id} --strategy ${strategy}`, strategy },
      assumptions_and_limitations: [
        "Modeled discrete simulation; does not prove production distributed-system behavior.",
        "Witness integrity digest is not a cryptographic authenticity signature.",
        "Automatic witness minimization is not enabled in this version.",
      ],
    };
    const witnessId = await canonicalDigest(witnessBody);
    witnesses.push({ witness_id: witnessId, ...witnessBody });
  }

  return {
    report_schema_version: REPORT_SCHEMA_VERSION,
    engine_semantics_version: ENGINE_SEMANTICS_VERSION,
    scenario_id: scenario.scenario_id,
    scenario_digest: scenarioDigest,
    mode: "simulation",
    strategy,
    attempt_count: attList.length,
    committed_effect_count: committed.length,
    final_worker_outcome: finalOutcome,
    attempts: attList,
    committed_effects: committed,
    trace,
    invariants,
    witnesses,
  };
}

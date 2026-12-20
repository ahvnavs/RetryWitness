/**
 * Web Worker adapter for the RetryWitness browser-native simulation runtime.
 */

import { compareStrategies, runSimulation } from "../runtime/index.js";

export const WORKER_PROTOCOL_VERSION = "1.0";

self.onmessage = async (event) => {
  const msg = event.data;
  if (!msg || typeof msg !== "object" || typeof msg.request_id !== "string") {
    self.postMessage({
      protocol_version: WORKER_PROTOCOL_VERSION,
      request_id: null,
      status: "invalid_input",
      error: "Invalid worker message: missing request_id",
    });
    return;
  }

  try {
    if (msg.type === "run") {
      const result = await runSimulation(msg.scenario, msg.strategy, msg.options ?? {});
      self.postMessage({
        protocol_version: WORKER_PROTOCOL_VERSION,
        request_id: msg.request_id,
        status: "ok",
        result,
      });
      return;
    }
    if (msg.type === "compare") {
      const results = await compareStrategies(msg.scenario, msg.strategies, msg.options ?? {});
      self.postMessage({
        protocol_version: WORKER_PROTOCOL_VERSION,
        request_id: msg.request_id,
        status: "ok",
        results,
      });
      return;
    }
    self.postMessage({
      protocol_version: WORKER_PROTOCOL_VERSION,
      request_id: msg.request_id,
      status: "invalid_input",
      error: `Unsupported message type: ${msg.type}`,
    });
  } catch (err) {
    const isUnsupported = err?.message?.startsWith("UnsupportedContractError:");
    self.postMessage({
      protocol_version: WORKER_PROTOCOL_VERSION,
      request_id: msg.request_id,
      status: isUnsupported ? "unsupported" : "internal_error",
      error: err?.message ?? String(err),
    });
  }
};

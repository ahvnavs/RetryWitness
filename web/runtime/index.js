/**
 * Public API for the RetryWitness browser-native simulation runtime.
 */

export {
  CanonicalJsonError,
  canonicalDigest,
  canonicalizeValue,
  parseCanonicalJson,
  sha256Digest,
} from "./canonical.js";

export {
  ENGINE_SEMANTICS_VERSION,
  KNOWN_INVARIANT_IDS,
  REPORT_SCHEMA_VERSION,
  WITNESS_SCHEMA_VERSION,
  runSimulation,
} from "./engine.js";

export async function compareStrategies(scenario, strategies = ["S1", "S2", "S3", "S4"], options = {}) {
  const { runSimulation } = await import("./engine.js");
  const results = [];
  for (const s of strategies) {
    results.push(await runSimulation(scenario, s, options));
  }
  return results;
}

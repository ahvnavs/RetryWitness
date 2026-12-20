import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  CanonicalJsonError,
  canonicalDigest,
  canonicalizeValue,
  parseCanonicalJson,
  runSimulation,
} from "../runtime/index.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..", "..");

test("canonical JSON fixtures match Python reference", async () => {
  const raw = fs.readFileSync(
    path.join(REPO_ROOT, "tests", "fixtures", "canonical_json_fixtures.json"),
    "utf8"
  );
  const data = JSON.parse(raw);

  for (const c of data.valid) {
    const parsed = parseCanonicalJson(c.raw);
    assert.equal(canonicalizeValue(parsed), c.expected_canonical, c.name);
    assert.equal(await canonicalDigest(parsed), c.expected_digest, c.name);
  }
  for (const c of data.invalid) {
    assert.throws(() => parseCanonicalJson(c.raw), CanonicalJsonError, c.name);
  }
});

test("simulation conformance fixtures (19 cases) match Python reference", async () => {
  const raw = fs.readFileSync(
    path.join(REPO_ROOT, "tests", "fixtures", "simulation_conformance_fixtures.json"),
    "utf8"
  );
  const data = JSON.parse(raw);
  assert.equal(data.cases.length, 19);

  for (const c of data.cases) {
    const res = await runSimulation(c.scenario, c.strategy, {
      concurrent_workers: c.concurrent_workers,
      timeout_ticks: c.timeout_ticks,
    });
    assert.equal(res.scenario_digest, c.expected_scenario_digest, c.fixture_id);
    assert.equal(res.committed_effect_count, c.expected_effects, c.fixture_id);
    assert.equal(res.attempt_count, c.expected_attempts, c.fixture_id);
    assert.equal(res.final_worker_outcome, c.expected_outcome, c.fixture_id);
  }
});

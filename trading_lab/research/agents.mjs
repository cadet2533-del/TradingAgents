// Fixed orchestration of independent TradingAgents runs backed by local llama.cpp.
import { createHash } from "node:crypto";
import { appendFile, readFile } from "node:fs/promises";
import { runAgent } from "../../dist/agents/loop.js";
import { openAICompatibleClient } from "../../dist/models/openai-compatible.js";
import { ToolRegistry } from "../../dist/tools/registry.js";

const [inputsPath, journalPath] = process.argv.slice(2);
if (!inputsPath || !journalPath) throw new Error("Usage: node agents.mjs INPUTS.json JOURNAL.jsonl");
const model = process.env.LAB_LOCAL_MODEL ?? "qwen3.5-2b";
const endpoint = new URL(process.env.LAB_LOCAL_ENDPOINT ?? "http://127.0.0.1:3002/v1");
if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1" || endpoint.pathname !== "/v1") {
  throw new Error("Stage 2 agents require a local OpenAI-compatible endpoint at http://127.0.0.1:PORT/v1");
}
const identity = process.env.LAB_MODEL_SHA256;
if (!identity || !/^[0-9a-f]{64}$/.test(identity))
  throw new Error("Set LAB_MODEL_SHA256 to the local weight digest");
const version = "stage2-monthly-v1";
const roles = {
  quant:
    "Assess trend quality across three anonymized spot markets. ALLOW when the set supports a long-only EMA strategy. Consider whether 1d and 7d moves agree and whether improvement is broad. BLOCK if the evidence is weak.",
  risk: "Assess recent loss and volatility across three anonymized spot markets. ALLOW only if the regime is acceptable for a small cash-only long book. Weigh broad drawdowns, volatility and abrupt reversals. BLOCK if the evidence is weak.",
  allocator:
    "Decide whether to permit new EMA portfolio entries until the next monthly checkpoint. Use the independent quant and risk votes and the numeric evidence. BLOCK if evidence is weak. Do not select assets or change risk or exits.",
};
const schema = {
  type: "object",
  additionalProperties: false,
  required: ["decision", "reason"],
  properties: {
    decision: { type: "string", enum: ["ALLOW", "BLOCK"] },
    reason: {
      type: "string",
      enum: ["broad_trend", "mixed_trend", "weak_trend", "high_risk", "acceptable_risk", "uncertain"],
    },
  },
};
const client = openAICompatibleClient({
  baseURL: endpoint.href,
  model,
  stallMs: 90_000,
  fetch: (url, options) => {
    const body = JSON.parse(options.body);
    body.response_format = {
      type: "json_schema",
      json_schema: { name: "market_vote", strict: true, schema },
    };
    return fetch(url, { ...options, body: JSON.stringify(body), redirect: "error" });
  },
});
const registry = new ToolRegistry([]);
const check = await fetch(`${endpoint}/models`, { redirect: "error", signal: AbortSignal.timeout(10_000) });
if (!check.ok || !(await check.json()).data.some((entry) => entry.id === model)) {
  throw new Error("The requested local model is not loaded");
}

async function ask(role, brief) {
  const events = [];
  const result = await runAgent(
    {
      name: role,
      system: `${roles[role]} Use only the supplied numbers and prior role reports. Return exactly JSON with decision and reason. All returns, volatility and drawdowns are already percentages. This is paper-only.`,
      tools: [],
      caps: { steps: 1, timeMs: 100_000 },
      maxOutputTokens: 48,
      finalOutputTokens: 48,
      sampling: { temperature: 0 },
    },
    JSON.stringify(brief),
    {
      client,
      registry,
      signal: AbortSignal.timeout(120_000),
      emit: (event) => {
        if (event.type === "notice") events.push(event.code);
      },
    },
  );
  let vote = null;
  try {
    const decoded = JSON.parse(result.answer);
    if (
      result.status === "completed" &&
      schema.properties.decision.enum.includes(decoded.decision) &&
      schema.properties.reason.enum.includes(decoded.reason)
    )
      vote = decoded;
  } catch {
    // Invalid output is journaled and fails closed.
  }
  return {
    role,
    status: result.status,
    finish: result.finish,
    usage: result.usage,
    error: result.error,
    output: result.answer,
    vote,
    notices: events,
  };
}

let old = "";
try {
  old = await readFile(journalPath, "utf8");
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}
const cached = new Map(
  old
    .trim()
    .split("\n")
    .filter(Boolean)
    .map((line) => {
      const row = JSON.parse(line);
      return [row.as_of, row];
    }),
);
for (const row of JSON.parse(await readFile(inputsPath, "utf8"))) {
  const hash = createHash("sha256")
    .update(JSON.stringify([version, model, identity, row]))
    .digest("hex");
  if (cached.has(row.as_of)) {
    if (cached.get(row.as_of).input_sha256 !== hash) throw new Error(`Stale journal entry: ${row.as_of}`);
    continue;
  }
  const features = { markets: row.markets };
  const analysts = await Promise.all(["quant", "risk"].map((role) => ask(role, features)));
  const allocation = await ask("allocator", {
    ...features,
    analyst_votes: analysts.map(({ role, vote }) => ({ role, vote })),
  });
  const agents = [...analysts, allocation];
  const valid = agents.every((agent) => agent.vote);
  const allow = valid && allocation.vote.decision === "ALLOW" && analysts[1].vote.decision === "ALLOW";
  const record = {
    as_of: row.as_of,
    model,
    model_sha256: identity,
    protocol: version,
    input_sha256: hash,
    features: row.markets,
    agents,
    decision: allow ? "ALLOW" : "BLOCK",
    reason: !valid
      ? "invalid_agent_output"
      : analysts[1].vote.decision === "BLOCK"
        ? "risk_veto"
        : "allocator_vote",
  };
  await appendFile(journalPath, `${JSON.stringify(record)}\n`);
  console.log(row.as_of, record.decision, record.reason);
}

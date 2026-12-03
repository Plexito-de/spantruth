// The parsers and the checks of docs/site/spans.js. Run: node --test tests/js/spans.test.mjs
// tests/test_spans_page.py runs this file under pytest, so CI runs it. The fixture dumps in
// tests/js/spans/ are the OpenTelemetry SDK's own exporter output (see that file).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  DumpError,
  cacheAboveInput,
  checkDump,
  doubleSpans,
  errorStatus,
  missingFinish,
  parseDump,
  splitJson,
  unended,
} from "../../docs/site/spans.js";

const dump = (name) => readFileSync(new URL(`./spans/${name}`, import.meta.url), "utf8");

// A span as parseDump returns it, with defaults for what a test does not care about.
let next = 0;
function span(name, attributes = {}, more = {}) {
  next += 1;
  return {
    name,
    traceId: "t1",
    spanId: `s${next}`,
    parentId: null,
    start: 0,
    end: 10,
    status: "UNSET",
    attributes,
    ...more,
  };
}
const chat = { "gen_ai.operation.name": "chat" };
const usage = { "gen_ai.usage.input_tokens": 1000, "gen_ai.usage.output_tokens": 200 };
const checks = (findings) => findings.map((f) => [f.check, f.span]);

test("splitJson reads concatenated values, strings with braces, and rejects other text", () => {
  assert.deepEqual(splitJson('{"a": "}{"}\n{"b": [1, {"c": "\\""}]}\n[2]'), [
    { a: "}{" },
    { b: [1, { c: '"' }] },
    [2],
  ]);
  assert.throws(() => splitJson('{"a": 1}\nINFO started\n'), DumpError);
  assert.throws(() => splitJson('{"a": '), DumpError);
  assert.deepEqual(splitJson("  \n"), []);
});

test("the console exporter dump: names, IDs, parents, status, times and attributes", () => {
  const { format, spans } = parseDump(dump("console-faulty.txt"));
  assert.equal(format, "console exporter");
  assert.equal(spans.length, 10);
  const inner = spans.find((s) => s.name === "Messages.create");
  const outer = spans.find((s) => s.spanId === inner.parentId);
  assert.equal(outer.name, "chat claude-sonnet-4-5");
  assert.equal(outer.traceId, inner.traceId);
  assert.equal(inner.attributes["gen_ai.usage.input_tokens"], 1000);
  assert.deepEqual(outer.attributes["gen_ai.response.finish_reasons"], ["end_turn"]);
  assert.equal(spans.find((s) => s.name === "chat gpt-4.1-nano").status, "ERROR");
  assert.equal(spans.find((s) => s.name === "chat gpt-4.1 stream").end, null);
  assert.ok(inner.start > outer.start && inner.end < outer.end);
});

test("the OTLP JSON dump reads the same spans as the console dump", () => {
  const otlp = parseDump(dump("otlp-faulty.json"));
  const console_ = parseDump(dump("console-faulty.txt"));
  assert.equal(otlp.format, "OTLP JSON");
  const view = (s) => [s.name, s.status, s.end === null, s.attributes];
  const sorted = (r) => r.spans.map(view).sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b)));
  assert.deepEqual(sorted(otlp), sorted(console_));
});

test("OTLP: every value type, numeric status codes, and a request in an array", () => {
  const request = {
    resourceSpans: [
      {
        scopeSpans: [
          {
            spans: [
              {
                traceId: "aa",
                spanId: "bb",
                parentSpanId: "",
                name: "chat x",
                startTimeUnixNano: "1764000000000000000",
                endTimeUnixNano: "1764000000001000000",
                status: { code: 2 },
                attributes: [
                  { key: "s", value: { stringValue: "v" } },
                  { key: "i", value: { intValue: "7" } },
                  { key: "d", value: { doubleValue: 1.5 } },
                  { key: "b", value: { boolValue: true } },
                  { key: "a", value: { arrayValue: { values: [{ stringValue: "stop" }] } } },
                  { key: "k", value: { kvlistValue: { values: [{ key: "x", value: { intValue: 1 } }] } } },
                ],
              },
            ],
          },
        ],
      },
    ],
  };
  const [s] = parseDump(JSON.stringify([request])).spans;
  assert.deepEqual(s.attributes, { s: "v", i: 7, d: 1.5, b: true, a: ["stop"], k: { x: 1 } });
  assert.equal(s.status, "ERROR");
  assert.equal(s.parentId, null);
  assert.equal(s.end - s.start, 1);
});

test("a dump with no spans, or of another shape, is an error, not a clean result", () => {
  assert.throws(() => parseDump(""), DumpError);
  assert.throws(() => parseDump('{"hello": 1}'), DumpError);
  assert.throws(() => parseDump("x".repeat(20_000_001)), DumpError);
});

test("double span: a parent and a child with the same usage", () => {
  const outer = span("chat a", { ...chat, ...usage });
  const inner = span("Messages.create", { ...chat, ...usage }, { parentId: outer.spanId });
  assert.deepEqual(checks(doubleSpans([outer, inner])), [["tokens.single-report", "chat a and Messages.create"]]);
});

test("double span: overlapping siblings with the same usage, and a chain of three is one finding", () => {
  const a = span("a", usage, { start: 0, end: 10 });
  const b = span("b", usage, { start: 5, end: 15 });
  assert.equal(doubleSpans([a, b]).length, 1);
  const c = span("c", usage);
  const d = span("d", usage, { parentId: c.spanId });
  const e = span("e", usage, { parentId: d.spanId });
  assert.deepEqual(checks(doubleSpans([c, d, e])), [["tokens.single-report", "c, d and e"]]);
});

test("not a double span: calls in sequence, other counts, other traces, one span with usage", () => {
  assert.deepEqual(doubleSpans([span("a", usage, { start: 0, end: 10 }), span("b", usage, { start: 10, end: 20 })]), []);
  const agent = span("agent", { "gen_ai.usage.input_tokens": 2000 });
  assert.deepEqual(doubleSpans([agent, span("chat", usage, { parentId: agent.spanId })]), []);
  assert.deepEqual(doubleSpans([span("a", usage), span("b", usage, { traceId: "t2" })]), []);
  const p = span("p", usage);
  assert.deepEqual(doubleSpans([p, span("http", {}, { parentId: p.spanId })]), []);
});

test("cache above input: reads and writes together above the input count", () => {
  const s = span("chat", {
    "gen_ai.usage.input_tokens": 100,
    "gen_ai.usage.cache_read.input_tokens": 60,
    "gen_ai.usage.cache_creation.input_tokens": 50,
  });
  const [f] = cacheAboveInput([s]);
  assert.equal(f.check, "input_tokens");
  assert.equal(f.attribute, "gen_ai.usage.input_tokens");
  assert.match(f.detail, /100/);
  const oi = span("llm", { "llm.token_count.prompt": 10, "llm.token_count.prompt_details.cache_read": 11 });
  assert.equal(cacheAboveInput([oi]).length, 1);
});

test("not cache above input: equal counts, no input count, or no cache count", () => {
  const all = { "gen_ai.usage.input_tokens": 900, "gen_ai.usage.cache_read.input_tokens": 900 };
  assert.deepEqual(cacheAboveInput([span("a", all)]), []);
  assert.deepEqual(cacheAboveInput([span("b", { "gen_ai.usage.cache_read.input_tokens": 900 })]), []);
  assert.deepEqual(cacheAboveInput([span("c", usage)]), []);
});

test("missing finish reason: a complete inference with output tokens and no reason", () => {
  const [f] = missingFinish([span("chat", { ...chat, ...usage })]);
  assert.equal(f.check, "finish_reasons");
  assert.equal(f.attribute, "gen_ai.response.finish_reasons");
  const empty = span("chat", { ...chat, ...usage, "gen_ai.response.finish_reasons": [] });
  assert.equal(missingFinish([empty]).length, 1);
  const oi = span("llm", { "openinference.span.kind": "LLM", "llm.token_count.completion": 5 });
  assert.equal(missingFinish([oi]).length, 1);
});

test("not a missing finish reason: a reason, a failure, no output count, not an inference, a partner has it", () => {
  const reason = { "gen_ai.response.finish_reasons": ["stop"] };
  assert.deepEqual(missingFinish([span("a", { ...chat, ...usage, ...reason })]), []);
  assert.deepEqual(missingFinish([span("b", { ...chat, ...usage }, { status: "ERROR" })]), []);
  assert.deepEqual(missingFinish([span("c", { ...chat, ...usage, "error.type": "timeout" })]), []);
  assert.deepEqual(missingFinish([span("d", { ...chat })]), []);
  assert.deepEqual(missingFinish([span("e", { "gen_ai.operation.name": "embeddings", ...usage })]), []);
  const outer = span("outer", { ...chat, ...usage, ...reason });
  const inner = span("inner", { ...chat, ...usage }, { parentId: outer.spanId });
  assert.deepEqual(missingFinish([outer, inner]), []);
});

test("error status: error.type with OK or no status, and Error with no error.type", () => {
  const typed = span("a", { ...chat, "error.type": "RateLimitError" }, { status: "OK" });
  const unset = span("b", { ...chat, "error.type": "RateLimitError" });
  const untyped = span("c", { ...chat }, { status: "ERROR" });
  assert.deepEqual(checks(errorStatus([typed, unset, untyped])), [
    ["error.status", "a"],
    ["error.status", "b"],
    ["error.type", "c"],
  ]);
});

test("not an error finding: both set, a non-LLM span, or an OpenInference or Langfuse span", () => {
  assert.deepEqual(errorStatus([span("a", { ...chat, "error.type": "x" }, { status: "ERROR" })]), []);
  assert.deepEqual(errorStatus([span("http", { "error.type": "500" })]), []);
  assert.deepEqual(errorStatus([span("llm", { "llm.token_count.prompt": 1 }, { status: "ERROR" })]), []);
  assert.deepEqual(errorStatus([span("lf", { "langfuse.observation.type": "generation" }, { status: "ERROR" })]), []);
});

test("unended: a span with no end time, and none for a span that ended", () => {
  assert.deepEqual(checks(unended([span("open", {}, { end: null }), span("done")])), [["span.ended", "open"]]);
});

test("each finding names its rule link and its bug class page", () => {
  const { findings } = checkDump(dump("console-faulty.txt"));
  const by = Object.fromEntries(findings.map((f) => [f.check, f]));
  assert.equal(by["tokens.single-report"].bug, "ST02");
  assert.equal(by["tokens.single-report"].classPage, "bugs/double-span.html");
  assert.equal(by["tokens.single-report"].ruleUrl, "method.html");
  assert.equal(by["input_tokens"].classPage, "bugs/cache-blind-tokens.html");
  assert.match(by["input_tokens"].ruleUrl, /^https:\/\/github\.com\/open-telemetry\//);
  assert.equal(by["span.ended"].classPage, "bugs/ghost-span.html");
  assert.equal(by["finish_reasons"].classPage, "bugs/silent-stop.html");
  assert.equal(by["error.status"].classPage, "bugs/false-ok.html");
});

test("the clean fixtures have no finding, in both formats", () => {
  assert.deepEqual(checkDump(dump("console-clean.txt")).findings, []);
  assert.deepEqual(checkDump(dump("otlp-clean.json")).findings, []);
  assert.equal(checkDump(dump("otlp-faulty.json")).findings.length, 6);
});

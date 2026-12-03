// The span checker. It reads a span dump in this page and lists what the spans themselves show
// is wrong. The dump never leaves the browser: this file makes no request of any kind, and the
// page's policy (connect-src 'none') blocks one if it tried.
//
// Every value from the dump goes into the page as text (textContent), never as markup, so a span
// name cannot inject HTML. The names and rules mirror src/spantruth/conventions.py, rules.py and
// bugclasses.py, and tests/test_spans_page.py keeps them equal.

export const MAX_BYTES = 20_000_000;

export class DumpError extends Error {}

// The attribute names of each fact, in the harness's order (conventions.FACTS). The JSON-encoded
// Langfuse usage is not read: a dump checker reads flat attributes only.
export const NAMES = {
  finish_reasons: ["gen_ai.response.finish_reasons", "llm.finish_reason"],
  input_tokens: [
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.prompt_tokens",
    "llm.usage.prompt_tokens",
    "llm.token_count.prompt",
  ],
  output_tokens: [
    "gen_ai.usage.output_tokens",
    "gen_ai.usage.completion_tokens",
    "llm.usage.completion_tokens",
    "llm.token_count.completion",
  ],
  cache_read_tokens: [
    "gen_ai.usage.cache_read.input_tokens",
    "gen_ai.usage.cache_read_input_tokens",
    "gen_ai.usage.input_tokens.cached",
    "llm.token_count.prompt_details.cache_read",
  ],
  cache_write_tokens: [
    "gen_ai.usage.cache_write.input_tokens",
    "gen_ai.usage.cache_creation.input_tokens",
    "gen_ai.usage.cache_creation_input_tokens",
    "gen_ai.usage.input_tokens.cache_write",
    "gen_ai.usage.cache_write_input_tokens",
    "llm.token_count.prompt_details.cache_write",
  ],
};

// The attributes that make a span an LLM call (conventions.LLM_MARKERS).
export const LLM_MARKERS = [
  "gen_ai.provider.name",
  "gen_ai.system",
  "llm.provider",
  "llm.system",
  "gen_ai.request.model",
  "llm.request.model_name",
  "llm.invocation_parameters",
  "gen_ai.response.model",
  "llm.response.model_name",
  "llm.model_name",
  "langfuse.observation.model.name",
  "gen_ai.response.id",
  ...NAMES.finish_reasons,
  ...NAMES.input_tokens,
  ...NAMES.output_tokens,
  ...NAMES.cache_read_tokens,
  ...NAMES.cache_write_tokens,
  "gen_ai.usage.reasoning.output_tokens",
  "gen_ai.usage.reasoning_tokens",
  "gen_ai.usage.output_tokens.reasoning",
  "gen_ai.usage.reasoning_output_tokens",
  "llm.token_count.completion_details.reasoning",
  "langfuse.observation.usage_details",
  "gen_ai.operation.name",
  "langfuse.observation.type",
];

const GENAI =
  "https://github.com/open-telemetry/semantic-conventions-genai/blob/6fd0d763a092db245a54104fc1124031eb3c51d2";
const RECORDING_ERRORS =
  "https://github.com/open-telemetry/semantic-conventions/blob/v1.44.0/docs/general/recording-errors.md";

// Each check this page runs: its bug class, and the permalink of its rule in rules.py. A rule
// that is spantruth's own has no permalink, and its text is on method.html.
export const RULES = {
  "tokens.single-report": ["ST02", ""],
  input_tokens: ["ST03", `${GENAI}/model/gen-ai/spans.yaml#L842-L866`],
  finish_reasons: ["ST09", `${GENAI}/model/gen-ai/registry.yaml#L210-L221`],
  "error.status": ["ST07", RECORDING_ERRORS],
  "error.type": ["ST07", `${GENAI}/model/gen-ai/spans.yaml#L3-L12`],
  "span.ended": ["ST01", `${GENAI}/docs/gen-ai/gen-ai-spans.md#L29-L31`],
};

// The bug classes the checks above can show: [name, page slug] (bugclasses.slug).
export const CLASSES = {
  ST01: ["Ghost span", "ghost-span"],
  ST02: ["Double span", "double-span"],
  ST03: ["Cache-blind tokens", "cache-blind-tokens"],
  ST07: ["False OK", "false-ok"],
  ST09: ["Silent stop", "silent-stop"],
};

// The operations whose response has a finish reason. Embeddings and agent spans have none.
const INFERENCE = new Set(["chat", "text_completion", "generate_content"]);

// ---------------------------------------------------------------------------------------------
// Reading a dump.

/**
 * Every top-level JSON value in the text, in order. The console exporter writes one object per
 * span with nothing between them, and the collector's file exporter writes one request per line,
 * so a dump is a sequence of values, not one. Text that is not JSON is an error, not skipped.
 */
export function splitJson(text) {
  const out = [];
  let i = 0;
  const n = text.length;
  while (i < n) {
    while (i < n && /\s/.test(text[i])) i++;
    if (i >= n) break;
    if (text[i] !== "{" && text[i] !== "[") {
      throw new DumpError(`This is not JSON at line ${lineOf(text, i)}. Paste only the exporter output.`);
    }
    const start = i;
    let depth = 0;
    let inString = false;
    for (; i < n; i++) {
      const c = text[i];
      if (inString) {
        if (c === "\\") i++;
        else if (c === '"') inString = false;
      } else if (c === '"') inString = true;
      else if (c === "{" || c === "[") depth++;
      else if (c === "}" || c === "]") {
        depth--;
        if (depth === 0) break;
      }
    }
    if (depth !== 0) throw new DumpError(`The JSON that starts at line ${lineOf(text, start)} does not end.`);
    i++;
    try {
      out.push(JSON.parse(text.slice(start, i)));
    } catch (err) {
      throw new DumpError(`The JSON at line ${lineOf(text, start)} does not parse: ${err.message}`);
    }
  }
  return out;
}

function lineOf(text, index) {
  let line = 1;
  for (let i = 0; i < index; i++) if (text[i] === "\n") line++;
  return line;
}

/** One OTLP AnyValue as a plain value. intValue is a string in OTLP JSON, as int64 is. */
function anyValue(v) {
  if (!v || typeof v !== "object") return null;
  if ("stringValue" in v) return v.stringValue;
  if ("intValue" in v) return Number(v.intValue);
  if ("doubleValue" in v) return Number(v.doubleValue);
  if ("boolValue" in v) return Boolean(v.boolValue);
  if ("arrayValue" in v) return (v.arrayValue?.values || []).map(anyValue);
  if ("kvlistValue" in v) return keyValues(v.kvlistValue?.values);
  if ("bytesValue" in v) return v.bytesValue;
  return null;
}

function keyValues(list) {
  const out = {};
  for (const kv of list || []) if (kv && typeof kv.key === "string") out[kv.key] = anyValue(kv.value);
  return out;
}

const OTLP_STATUS = { 0: "UNSET", 1: "OK", 2: "ERROR", STATUS_CODE_UNSET: "UNSET", STATUS_CODE_OK: "OK", STATUS_CODE_ERROR: "ERROR" };

/** Milliseconds from OTLP nanoseconds. Zero or absent means the span has no such time. */
function nanos(value) {
  if (value === undefined || value === null || value === "" || Number(value) === 0) return null;
  return Number(value) / 1e6;
}

function otlpSpans(request) {
  const out = [];
  for (const rs of request.resourceSpans || []) {
    for (const ss of rs.scopeSpans || rs.instrumentationLibrarySpans || []) {
      for (const s of ss.spans || []) {
        out.push({
          name: String(s.name ?? ""),
          traceId: String(s.traceId ?? ""),
          spanId: String(s.spanId ?? ""),
          parentId: s.parentSpanId ? String(s.parentSpanId) : null,
          start: nanos(s.startTimeUnixNano),
          end: nanos(s.endTimeUnixNano),
          status: OTLP_STATUS[s.status?.code ?? 0] ?? "UNSET",
          attributes: keyValues(s.attributes),
        });
      }
    }
  }
  return out;
}

/** Milliseconds from the console exporter's ISO time, with its microseconds kept. */
function isoTime(value) {
  if (typeof value !== "string") return null;
  const m = value.match(/^(.*T\d\d:\d\d:\d\d)(?:\.(\d+))?Z$/);
  if (!m) return null;
  const whole = Date.parse(`${m[1]}Z`);
  return Number.isNaN(whole) ? null : whole + Number(`0.${m[2] || "0"}`) * 1000;
}

function consoleSpan(s) {
  const status = String(s.status?.status_code ?? "UNSET").toUpperCase();
  return {
    name: String(s.name ?? ""),
    traceId: String(s.context?.trace_id ?? ""),
    spanId: String(s.context?.span_id ?? ""),
    parentId: s.parent_id ? String(s.parent_id) : null,
    start: isoTime(s.start_time),
    end: isoTime(s.end_time),
    status: ["UNSET", "OK", "ERROR"].includes(status) ? status : "UNSET",
    attributes: s.attributes && typeof s.attributes === "object" ? s.attributes : {},
  };
}

/** {format, spans} of an OTLP JSON or console exporter dump. */
export function parseDump(text) {
  if (text.length > MAX_BYTES) throw new DumpError("The dump is larger than 20 MB.");
  const formats = new Set();
  const spans = [];
  const take = (value) => {
    if (Array.isArray(value)) value.forEach(take);
    else if (value && typeof value === "object" && Array.isArray(value.resourceSpans)) {
      formats.add("OTLP JSON");
      spans.push(...otlpSpans(value));
    } else if (value && typeof value === "object" && "context" in value && "name" in value) {
      formats.add("console exporter");
      spans.push(consoleSpan(value));
    }
  };
  splitJson(text).forEach(take);
  if (!spans.length) {
    throw new DumpError(
      "No span in this text. The page reads OTLP JSON (resourceSpans) and the output of the OpenTelemetry Python ConsoleSpanExporter.",
    );
  }
  return { format: [...formats].join(" and "), spans };
}

// ---------------------------------------------------------------------------------------------
// The checks. Each one returns findings: {check, span, attribute, detail}.

/** [attribute name, value] of the first name of a fact that the span has, as conventions.lookup. */
function lookup(span, fact) {
  for (const name of NAMES[fact]) {
    const v = span.attributes[name];
    if (v !== undefined && v !== null && v !== "") return [name, v];
  }
  return null;
}

function count(span, fact) {
  const hit = lookup(span, fact);
  return hit && typeof hit[1] === "number" && Number.isFinite(hit[1]) ? hit[1] : null;
}

const isLlm = (span) => LLM_MARKERS.some((m) => m in span.attributes);
const only = (span, prefix) => {
  const keys = Object.keys(span.attributes);
  return keys.some((k) => k.startsWith(prefix)) && !keys.some((k) => k.startsWith("gen_ai."));
};
const key = (span) => `${span.traceId} ${span.spanId}`;

function names(list) {
  const all = list.map((s) => s.name);
  return all.length > 1 ? `${all.slice(0, -1).join(", ")} and ${all.at(-1)}` : all[0];
}

/** True when one span is an ancestor of the other in the dump. */
function related(a, b, byKey) {
  const above = (x, y) => {
    // At most one step per span, so a cycle in a malformed dump ends the walk.
    let steps = byKey.size;
    for (let p = x.parentId; p && steps-- > 0; p = byKey.get(`${x.traceId} ${p}`)?.parentId ?? null) {
      if (p === y.spanId) return true;
    }
    return false;
  };
  return above(a, b) || above(b, a);
}

const overlap = (a, b) => (a.start ?? -Infinity) < (b.end ?? Infinity) && (b.start ?? -Infinity) < (a.end ?? Infinity);

/** The same call: every usage count that both spans report is equal, and they share one. */
function sameUsage(a, b) {
  let shared = 0;
  for (const fact of ["input_tokens", "output_tokens"]) {
    const x = count(a, fact);
    const y = count(b, fact);
    if (x === null || y === null) continue;
    if (x !== y) return false;
    shared++;
  }
  return shared > 0;
}

/**
 * Groups of spans that report one call's usage more than once. Two spans are one call when they
 * report the same counts and one is the other's ancestor, or they are siblings that overlap in
 * time. Siblings in sequence are two calls, and an agent span that sums its calls has other
 * counts, so neither is a group.
 */
export function usageGroups(spans) {
  const byKey = new Map(spans.map((s) => [key(s), s]));
  const usage = spans.filter((s) => count(s, "input_tokens") !== null || count(s, "output_tokens") !== null);
  const root = new Map(usage.map((s) => [key(s), key(s)]));
  const find = (k) => (root.get(k) === k ? k : find(root.get(k)));
  for (let i = 0; i < usage.length; i++) {
    for (let j = i + 1; j < usage.length; j++) {
      const a = usage[i];
      const b = usage[j];
      if (a.traceId !== b.traceId || !sameUsage(a, b)) continue;
      const siblings = a.parentId === b.parentId && overlap(a, b);
      if (siblings || related(a, b, byKey)) root.set(find(key(a)), find(key(b)));
    }
  }
  const groups = new Map();
  for (const s of usage) {
    const k = find(key(s));
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(s);
  }
  // In start order, so the outer span of a call comes first.
  const byStart = (a, b) => (a.start ?? 0) - (b.start ?? 0);
  return [...groups.values()].filter((g) => g.length > 1).map((g) => g.sort(byStart));
}

/** tokens.single-report: one call reports its usage on one span. */
export function doubleSpans(spans) {
  return usageGroups(spans).map((group) => ({
    check: "tokens.single-report",
    span: names(group),
    attribute: [...new Set(group.flatMap((s) => ["input_tokens", "output_tokens"].map((f) => lookup(s, f)?.[0]).filter(Boolean)))].join(", "),
    detail: `usage on ${group.length} spans of one call, with the same counts. A backend that sums token attributes counts this call ${group.length === 2 ? "twice" : `${group.length} times`}.`,
  }));
}

/**
 * input_tokens: the input count includes cached tokens, so cache reads and writes together never
 * exceed it. The rule holds for every provider: for one whose own input count leaves the cache
 * out, the instrumentation must add it. So the dump decides it without knowing the provider.
 */
export function cacheAboveInput(spans) {
  const out = [];
  for (const s of spans) {
    const input = lookup(s, "input_tokens");
    const read = count(s, "cache_read_tokens") ?? 0;
    const write = count(s, "cache_write_tokens") ?? 0;
    if (!input || typeof input[1] !== "number" || read + write <= input[1]) continue;
    out.push({
      check: "input_tokens",
      span: s.name,
      attribute: input[0],
      detail: `input ${input[1]} is below cache reads ${read} plus cache writes ${write}: cache tokens left out of the input count.`,
    });
  }
  return out;
}

/**
 * finish_reasons: a complete inference response has a finish reason. A span counts as complete
 * when it reports output tokens and no error: a provider sends the usage with or after the finish
 * reason, so a stream the app left early is not flagged. When another span of the same call has
 * the reason, the call has it, as the harness grades per call.
 */
export function missingFinish(spans) {
  const partners = new Map();
  for (const group of usageGroups(spans)) for (const s of group) partners.set(key(s), group);
  const has = (s) => {
    const hit = lookup(s, "finish_reasons");
    return Boolean(hit) && !(Array.isArray(hit[1]) && !hit[1].length);
  };
  return spans
    .filter((s) => {
      const op = s.attributes["gen_ai.operation.name"];
      const inference = INFERENCE.has(op) || s.attributes["openinference.span.kind"] === "LLM";
      const failed = s.status === "ERROR" || Boolean(s.attributes["error.type"]);
      if (!inference || failed || count(s, "output_tokens") === null || only(s, "langfuse.")) return false;
      return !(partners.get(key(s)) || [s]).some(has);
    })
    .map((s) => ({
      check: "finish_reasons",
      span: s.name,
      attribute: NAMES.finish_reasons[0],
      detail: "the span reports output tokens, so the response finished, and it has no finish reason.",
    }));
}

/**
 * error.status and error.type: a call that ended in an error sets the status to Error and names
 * the error. OpenInference and Langfuse spans record errors without error.type, so the harness
 * does not ask them for it, and neither does this page.
 */
export function errorStatus(spans) {
  const out = [];
  for (const s of spans.filter(isLlm)) {
    const type = s.attributes["error.type"];
    if (type !== undefined && type !== null && type !== "" && s.status !== "ERROR") {
      out.push({
        check: "error.status",
        span: s.name,
        attribute: "error.type",
        detail: `error.type is ${JSON.stringify(type)} and the status is ${s.status}, not ERROR.`,
      });
    } else if (s.status === "ERROR" && (type === undefined || type === null || type === "")) {
      if (only(s, "llm.") || only(s, "langfuse.")) continue;
      out.push({
        check: "error.type",
        span: s.name,
        attribute: "error.type",
        detail: "the status is ERROR and the span has no error.type.",
      });
    }
  }
  return out;
}

/** span.ended: every span ends. A dump shows an open span with no end time. */
export function unended(spans) {
  return spans
    .filter((s) => s.end === null)
    .map((s) => ({ check: "span.ended", span: s.name, attribute: "end time", detail: "the span never ended." }));
}

export const CHECKS = [doubleSpans, cacheAboveInput, missingFinish, errorStatus, unended];

/** Everything the page shows for one dump: the format, the counts and the findings. */
export function checkDump(text) {
  const { format, spans } = parseDump(text);
  const findings = CHECKS.flatMap((c) => c(spans)).map((f) => {
    const [bug, url] = RULES[f.check];
    return { ...f, bug, ruleUrl: url || "method.html", classPage: `bugs/${CLASSES[bug][1]}.html` };
  });
  return { format, spans: spans.length, traces: new Set(spans.map((s) => s.traceId)).size, findings };
}

// ---------------------------------------------------------------------------------------------
// The page. Nothing below runs under node.

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

/** An attribute name in code, with a line break allowed after each dot and never mid-word. */
function dotted(text) {
  const code = el("code", { class: "name" });
  text.split(/(?<=[.,])/).forEach((part, i) => {
    if (i) code.append(el("wbr"));
    code.append(part);
  });
  return code;
}

function render(out, result) {
  out.replaceChildren();
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  out.append(
    el("p", {}, `Read ${plural(result.spans, "span")} in ${plural(result.traces, "trace")} from ${result.format}. Nothing was sent anywhere.`),
  );
  const section = el("section", { class: "result" });
  if (!result.findings.length) {
    section.append(
      el("p", {}, el("span", { class: "v pass" }, "no finding"), " None of the five checks found a problem in these spans."),
      el("p", { class: "muted" }, "A dump shows only what the library recorded. Whether the counts match what the provider sent needs the wire: run doctor."),
    );
    out.append(section);
    return;
  }
  section.append(el("h2", {}, `${plural(result.findings.length, "finding")}`));
  const labels = ["Span", "Attribute", "Finding", "Rule", "Bug class"];
  const header = el("tr", {}, ...labels.map((h) => el("th", { scope: "col" }, h)));
  const rows = result.findings.map((f) => {
    const [name, slug] = CLASSES[f.bug];
    const cells = [
      el("code", {}, f.span),
      dotted(f.attribute),
      f.detail,
      el("a", { href: f.ruleUrl }, el("code", {}, f.check)),
      el("a", { href: `bugs/${slug}.html` }, `${f.bug} ${name}`),
    ];
    // The label shows above each cell on a phone, where the table stacks (spans.css).
    return el("tr", {}, ...cells.map((c, i) => el("td", { "data-label": labels[i] }, c)));
  });
  const table = el("table", { class: "findings" }, el("thead", {}, header), el("tbody", {}, ...rows));
  section.append(el("div", { class: "wrap" }, table));
  out.append(section);
}

async function readFile(file) {
  if (file.size > MAX_BYTES) throw new DumpError("The dump is larger than 20 MB.");
  return file.text();
}

export function start() {
  const form = document.getElementById("form");
  const input = document.getElementById("dump");
  const picker = document.getElementById("file");
  const out = document.getElementById("result");
  const status = document.getElementById("status");

  function run(text) {
    status.textContent = "";
    try {
      render(out, checkDump(text));
      out.focus();
    } catch (err) {
      out.replaceChildren();
      status.textContent = err instanceof DumpError ? err.message : `The dump could not be read: ${err.message}`;
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!input.value.trim()) {
      status.textContent = "Paste a span dump or choose a file first.";
      input.focus();
      return;
    }
    run(input.value);
  });
  async function take(file) {
    try {
      const text = await readFile(file);
      input.value = text;
      run(text);
    } catch (err) {
      status.textContent = err.message;
    }
  }
  picker.addEventListener("change", () => picker.files[0] && take(picker.files[0]));
  for (const ev of ["dragenter", "dragover"]) {
    input.addEventListener(ev, (e) => {
      e.preventDefault();
      input.classList.add("drop");
    });
  }
  for (const ev of ["dragleave", "drop"]) input.addEventListener(ev, () => input.classList.remove("drop"));
  input.addEventListener("drop", (e) => {
    e.preventDefault();
    const file = e.dataTransfer?.files?.[0];
    if (file) take(file);
  });
}

if (typeof document !== "undefined") start();

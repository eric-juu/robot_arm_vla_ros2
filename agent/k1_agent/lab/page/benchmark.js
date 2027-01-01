// The benchmark part of the Lab's page (k1_agent/lab/benchmark.py). Uses the helpers of lab.js.

let benchmark = null;                                   // the one on show
let others = [];                                        // benchmarks shown together with it
let conditions = [], skillChoices = [], typedModels = [];
const QUESTIONS = {
  learn: ["practise", "Each model practises every task several times and starts with nothing. Gives the success rate of each model, and success against cost.",
    () => [{name: "from nothing", skills: [], keep: false, record: true}]],
  experience: ["practise", "The model does the tasks one after the other. Once it starts every task from nothing, once it keeps what it learned on the tasks before. Choose two or more tasks.",
    () => [{name: "from nothing", skills: [], keep: false, record: true}, {name: "keeps what it learns", skills: [], keep: true, record: true}]],
  transfer: ["write", "Zero-shot: the model writes a program for a task without trying anything, once without skills and once with skills from other tasks.",
    () => [{name: "no skills", skills: [], keep: false, record: false}, {name: "with skills", skills: [], keep: false, record: false}]],
  test: ["test", "Runs programs that are saved here already, on new layouts. No AI, no costs.", () => [{name: "program 1", skills: [], keep: false, record: false}]],
};
const NUMBERS = {       // setting -> [label, step, explanation]
  repeats: ["Practices per model and task", 1, "One practice can be good or bad luck"],
  checks: ["New layouts for each program", 1, ""],
  learn_usd: ["Most a practice may cost (US$)", "any", "With a subscription this uses up the plan's limits instead"],
  learn_minutes: ["Time for a practice (minutes)", 1, ""],
  max_cost_usd: ["Limit for everything (US$)", "any", "It pauses there, and you can go on with a higher limit"],
  spread: ["How much things move (%)", 10, "100 is the usual: each task has its own distances and angles"],
  seed: ["Seed of the new layouts", 1, "The same seed gives the same layouts, so results can be compared"],
  practice_seed: ["Seed of the practice layouts", 1, ""],
  admit_checks: ["Layouts that decide if a skill is kept", 1, "It has to work on 8 in 10"],
  at_once: ["Practices at the same time", 1, ""],
};
const factor = (name) => name === "spread" ? 100 : 1;
const SHORT = {"two-buttons": "Two buttons", chip: "Frozen chip", stack: "Stacking", tower: "Tower", row: "Row"};
const shortTask = (key) => SHORT[key] || taskOf(key);
const taskOf = (key) => ((library.learn_tasks || {})[key] || {name: key}).name;
const checked = (box) => [...box.querySelectorAll("input:checked")].map((i) => i.value);

// ---- the form ----

function openBenchmark(spec) {
  shown = null;
  const limits = library.benchmark_limits, question = !spec ? "learn" : spec.how === "test" ? "test" : spec.how === "write" ? "transfer" : spec.conditions.some((c) => c.keep) ? "experience" : "learn";
  $("bm-question").value = question;
  $("bm-name").value = spec ? spec.name : "";
  $("bm-tasks").replaceChildren(...Object.entries(library.learn_tasks).map(([k, t]) => el("label", {className: "model"},
    el("input", {type: "checkbox", value: k, checked: spec ? spec.tasks.includes(k) : k === "two-buttons"}), el("span", {textContent: t.name}))));
  $("bm-numbers").replaceChildren(...Object.entries(NUMBERS).map(([k, [label, step, why]]) => el("label", {className: "field"}, label,
    el("input", {id: `bm-${k}`, type: "number", min: limits[k][1] * factor(k), max: limits[k][2] * factor(k), step, value: (spec ? spec[k] : limits[k][0]) * factor(k), title: why}), why ? el("small", {textContent: why}) : null)));
  $("bm-again").checked = !!spec && spec.again;
  $("bm-reference").checked = !spec || spec.reference;
  $("bm-must").checked = !spec || !!spec.must_write;
  conditions = spec ? spec.conditions.map((c) => ({...c, skills: [...c.skills]})) : QUESTIONS[question][2]();
  if (spec && spec.how !== "test") typedModels = [...new Set([...typedModels, ...spec.models])];
  renderBenchmarkModels(spec ? spec.models : null);
  $("bm-error").textContent = "";
  show("benchmark-form");
  renderLists();
  scrollTo(0, 0);
  showConditions();
  call("skill-choices").then((r) => { skillChoices = r.skills; showConditions(); }).catch((e) => { $("bm-error").textContent = e.message; });
}
$("new-benchmark").addEventListener("click", () => openBenchmark());

function renderBenchmarkModels(chosen) {
  const known = state && state.models || [], listed = known.map((m) => m.model), box = $("bm-models");
  chosen = chosen || checked(box);
  box.dataset.known = JSON.stringify(state && state.models);
  const own = typedModels.filter((m) => !listed.includes(m)).map((m) => {
    const account = state && state.accounts && state.accounts[m.split(":")[0]];
    return {model: m, ready: !!(account && account.ready), detail: account ? account.detail : "checking…"};
  });
  box.replaceChildren(...[...known, ...own].map((m) => el("label", {className: "model"}, el("input", {type: "checkbox", value: m.model, checked: chosen.includes(m.model), disabled: !m.ready}),
    el("span", {}, names(m.model).join(" · "), el("small", {textContent: m.detail})))), ...(known.length ? [] : [el("p", {className: "muted", textContent: "Checking which AIs are signed in…"})]));
  planSoon();
}
$("bm-add").addEventListener("click", () => {
  const model = $("bm-other").value.trim();
  if (!isModel(model)) { $("bm-error").textContent = howToWrite(); return; }
  $("bm-error").textContent = "";
  typedModels = [...new Set([...typedModels, model])];
  $("bm-other").value = "";
  renderBenchmarkModels([...checked($("bm-models")), model]);
});
$("bm-other").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("bm-add").click(); } });

$("bm-question").addEventListener("change", () => { conditions = QUESTIONS[$("bm-question").value][2](); showConditions(); planSoon(); });

function showConditions() {
  const question = $("bm-question").value, [how, words] = QUESTIONS[question];
  $("bm-explain").textContent = words;
  $("bm-ai").hidden = how === "test";
  $("bm-starts-title").textContent = how === "test" ? "Programs" : "What it starts with";
  $("bm-more-conditions").textContent = how === "test" ? "Add another program" : "Add another start to compare";
  $("bm-more-conditions").disabled = conditions.length >= 6;
  $("bm-again").closest("label").hidden = !conditions.some((c) => c.keep);
  $("bm-must").closest("label").hidden = how !== "practise";
  for (const k of ["repeats", "learn_usd", "learn_minutes", "max_cost_usd", "practice_seed", "at_once"]) $(`bm-${k}`).closest("label").hidden = how === "test";
  $("bm-admit_checks").closest("label").hidden = !conditions.some((c) => c.keep);
  const usable = skillChoices.filter((s) => how !== "test" || s.code), named = (ref) => skillChoices.find((s) => s.ref === ref) || {name: ref, from: ""};
  $("bm-conditions").replaceChildren(...conditions.map((c, i) => {
    const pick = el("select", {ariaLabel: how === "test" ? "Program" : "Add a skill"}, new Option(how === "test" ? "choose a program…" : c.skills.length ? "add another skill…" : "no skills; add one…", ""),
      ...usable.filter((s) => !c.skills.includes(s.ref)).map((s) => new Option(`${s.name}  (${s.from})`, s.ref)));
    pick.addEventListener("change", () => {
      if (how === "test") { c.skills = [pick.value]; if (/^program \d+$/.test(c.name)) c.name = named(pick.value).name.slice(0, 50) + (conditions.some((o) => o !== c && o.name === named(pick.value).name.slice(0, 50)) ? ` ${i + 1}` : ""); }
      else c.skills.push(pick.value);
      showConditions(); planSoon();
    });
    const tick = (key, title, detail) => el("label", {className: "model"}, el("input", {type: "checkbox", checked: c[key], onchange: (e) => { c[key] = e.target.checked; showConditions(); planSoon(); }}), el("span", {}, title, el("small", {textContent: detail})));
    return el("div", {className: "condition"}, el("label", {className: "field"}, "Called", el("input", {type: "text", maxLength: 60, value: c.name, oninput: (e) => { c.name = e.target.value; }})),
      el("div", {className: "chosen"}, ...c.skills.map((ref) => el("button", {type: "button", title: "Take it out", textContent: `${named(ref).name} (${named(ref).from}) ×`, onclick: () => { c.skills = c.skills.filter((s) => s !== ref); showConditions(); planSoon(); }}))),
      how === "test" && c.skills.length ? null : el("label", {className: "field"}, how === "test" ? "Program" : "Skills", pick),
      how !== "practise" ? null : tick("keep", "Keeps what it learns", "skills from the tasks before join it, if they work"),
      how !== "practise" ? null : tick("record", "Can look up every step of a failed try", "otherwise it only sees how the try ended"),
      conditions.length > 1 ? el("button", {type: "button", className: "link", textContent: "Remove", onclick: () => { conditions.splice(i, 1); showConditions(); planSoon(); }}) : null);
  }));
}
$("bm-more-conditions").addEventListener("click", () => {
  const how = QUESTIONS[$("bm-question").value][0], last = conditions[conditions.length - 1] || {record: true};
  conditions.push({name: how === "test" ? `program ${conditions.length + 1}` : `start ${conditions.length + 1}`, skills: how === "test" ? [] : [...(last.skills || [])], keep: false, record: last.record});
  showConditions();
  planSoon();
});

function readBenchmark() {
  const effort = $("bm-effort").value, takes = (m) => (library.harnesses[m.split(":")[0]] || {}).effort;
  const spec = {how: QUESTIONS[$("bm-question").value][0], name: $("bm-name").value.trim() || null, tasks: checked($("bm-tasks")), conditions, again: $("bm-again").checked,
    models: checked($("bm-models")).map((m) => effort && !m.includes("@") && takes(m) ? `${m}@${effort}` : m), reference: $("bm-reference").checked, must_write: $("bm-must").checked};
  for (const k of Object.keys(NUMBERS)) spec[k] = +$(`bm-${k}`).value / factor(k);
  return spec;
}
let planning = null, asked = 0;
function planSoon() { clearTimeout(planning); planning = setTimeout(showPlan, 250); }
async function showPlan() {
  const mine = ++asked;
  let words, warnings = [];
  try {
    const p = await act("plan-benchmark", {benchmark: readBenchmark()});
    words = `${p.practices ? `${p.practices} ${QUESTIONS[$("bm-question").value][0] === "write" ? "programs to write" : "practices"}${p.going_back ? `, and up to ${p.going_back} more when it goes back` : ""}: at most ${money(p.most_usd)}, and it stops at ${money(p.spec.max_cost_usd)}. ` : ""}Then ${p.tests} test runs without AI, free.`;
    warnings = p.warnings;
  } catch (e) { words = `Not ready yet: ${e.message}.`; }
  if (mine !== asked) return;
  $("bm-plan").textContent = words;
  $("bm-warnings").replaceChildren(...warnings.map((w) => el("li", {textContent: w})));
}
$("benchmark-form").addEventListener("input", planSoon);
$("bm-run").addEventListener("click", async () => {
  $("bm-run").disabled = true;
  $("bm-error").textContent = "";
  try {
    const {id} = await act("run-benchmark", {benchmark: readBenchmark()});
    await loadLibrary();
    await showBenchmark(id);
  } catch (e) { $("bm-error").textContent = e.message; }
  $("bm-run").disabled = false;
});

// ---- the result ----

async function showBenchmark(id, again) {
  const next = await call(`benchmark/${id}`);
  if (again && ($("benchmark-result").hidden || benchmark.id !== id)) return;
  shown = null;
  const lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.benchmark === id;
  const news = !again || JSON.stringify(next) !== JSON.stringify(benchmark) || $("br-actions").dataset.active !== String(active);
  if (!again) others = [];
  benchmark = next;
  show("benchmark-result");
  renderLive($("br-live"), active ? lab.live : []);
  if (!again) { renderLists(); scrollTo(0, 0); }
  if (!news) return;
  $("br-actions").dataset.active = active;
  const b = next, spec = b.spec, free = spec.how === "test";
  $("br-name").textContent = spec.name;
  $("br-about").textContent = `${{practise: "The AI practises and writes a program", write: "The AI writes a program without trying it", test: "Programs that existed already, no AI"}[spec.how]}. ` +
    `${free ? "" : `${spec.repeats} time${spec.repeats > 1 ? "s" : ""} per model and task. `}Each program runs on ${spec.checks} new layouts. Started ${b.started}.${free ? "" : ` So far ${money(b.cost_usd)} of at most ${money(spec.max_cost_usd)}.`}`;
  $("br-note").textContent = (active ? "" : b.finished ? "Finished. " : `Not finished. ${b.note} `) + (b.broke_off.length ? `${b.broke_off.length} practice${b.broke_off.length > 1 ? "s" : ""} broke off and ${b.broke_off.length > 1 ? "don't" : "doesn't"} count.` : "");
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: spec.max_cost_usd, ariaLabel: "Limit for everything in US$", style: "width: 90px"});
  $("br-actions").replaceChildren(...(active ? [] : [
    ...(b.finished || b.old ? [] : [el("button", {className: "primary", textContent: "Continue", onclick: async () => {
      try { await act("resume-benchmark", {id, max_cost_usd: +limit.value}); } catch (e) { alert(e.message); }
    }}), free ? null : el("label", {className: "row"}, "with a limit of $", limit)].filter(Boolean)),
    el("button", {textContent: "Edit and run again", onclick: () => openBenchmark(spec)}),
    el("button", {textContent: "Table for a spreadsheet (CSV)", onclick: () => { location.href = `/api/benchmarks.csv?ids=${[id, ...others.map((o) => o.id)].join(",")}`; }}),
    el("button", {textContent: "Export everything", onclick: () => download(`${spec.name} benchmark`, b)}),
    el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this benchmark, its pictures and the skills it wrote?")) return;
      try { await act("delete-benchmark", {id}); } catch (e) { return alert(e.message); }
      benchmark = null;
      show("empty");
      await loadLibrary();
    }})]));
  drawResults();
}

$("br-compare").addEventListener("change", async () => {
  const id = $("br-compare").value;
  if (!id) return;
  try { others = [...others, await call(`benchmark/${id}`)]; } catch (e) { alert(e.message); }
  drawResults();
});

// every model and start on show: {name, short, model, line, from}
function shownLines() {
  const all = [benchmark, ...others], models = new Set(all.flatMap((b) => b.spec.models)), starts = new Set(all.flatMap((b) => b.spec.conditions.map((c) => c.name)));
  const tools = new Set([...models].map((m) => names(m)[1]));
  return all.flatMap((b) => b.lines.map((line) => {
    const [model, tool] = names(line.model), bits = line.model === "no-ai" ? [line.condition] : [tools.size > 1 ? `${model}, ${tool}` : model, ...(starts.size > 1 ? [line.condition] : [])];
    return {line, b, model, tool, name: bits.join(", "), from: b.spec.name, free: b.spec.how === "test"};
  }));
}
const middle = (cell) => cell && cell.mean != null ? cell.mean : null;

function drawResults() {
  $("tip").hidden = true;
  const all = [benchmark, ...others], lines = shownLines(), taskKeys = [...new Set(all.flatMap((b) => b.spec.tasks))];
  const left = (library.benchmarks || []).filter((b) => !all.some((o) => o.id === b.id));
  $("br-compare-field").hidden = !left.length;
  $("br-compare").replaceChildren(new Option(others.length ? "add another…" : "only this benchmark", ""), ...left.map((b) => new Option(`${b.name}, ${b.started}`, b.id)));
  $("br-others").replaceChildren(...others.map((o) => el("button", {textContent: `${o.spec.name} ×`, title: "Take it out", onclick: () => { others = others.filter((x) => x !== o); drawResults(); }})));
  const seeds = new Set(all.map((b) => `${b.spec.seed} ${b.spec.checks} ${b.spec.spread}`));
  const heads = (...words) => el("thead", {}, el("tr", {}, ...words.map((t) => el("th", {scope: "col", textContent: t}))));
  const cell = (c) => {
    if (!c) return el("td", {textContent: "–"});
    if (c.mean == null) return el("td", {}, "–", el("small", {textContent: c.tests ? `${c.tests} tests so far` : ""}));
    const back = c.again && c.again.mean != null ? `, ${percent(c.again.mean)} after going back` : "";
    return el("td", {}, percent(c.mean), el("small", {textContent: (c.done > 1 ? `${percent(c.low)} to ${percent(c.high)}` : `${c.sessions.find((s) => s.score != null).ok} of ${c.sessions.find((s) => s.score != null).tests || "no program"}`) + back}));
  };
  const references = taskKeys.map((t) => all.map((b) => (b.reference || {})[t]).find(Boolean));
  $("br-table").replaceChildren(heads(...(lines.some((l) => !l.free) ? ["Model and start"] : ["Program"]), ...taskKeys.map(shortTask), ...(taskKeys.length > 1 ? ["All its tasks"] : []), "Said done, but wasn't", "Cost per practice", "Time per practice"),
    el("tbody", {}, ...lines.map((l) => {
      const did = Object.values(l.line.tasks).filter((c) => c.minutes != null), minutes = did.length ? did.reduce((a, c) => a + c.minutes, 0) / did.length : null;
      return el("tr", {}, el("th", {scope: "row"}, l.name, el("small", {textContent: others.length ? l.from : l.name.includes(l.tool) ? "" : l.tool})), ...taskKeys.map((t) => cell(l.line.tasks[t])),
        ...(taskKeys.length > 1 ? [el("td", {}, l.line.mean == null ? "–" : percent(l.line.mean), l.line.complete ? null : el("small", {textContent: "not complete"}))] : []),
        el("td", {textContent: l.line.tests ? `${l.line.false_successes} of ${l.line.tests}` : "–"}), el("td", {textContent: l.free ? "free" : money(l.line.cost_usd)}), el("td", {textContent: l.free || minutes == null ? "–" : `${Math.round(minutes)} min`}));
    }), ...(references.some(Boolean) ? [el("tr", {}, el("th", {scope: "row"}, "Reference", el("small", {textContent: "a fixed program, no AI"})),
      ...references.map((r) => el("td", {}, r ? percent(r.ok / r.tests) : "–", r ? el("small", {textContent: `${r.ok} of ${r.tests}`}) : null)), ...(taskKeys.length > 1 ? [el("td", {textContent: ""})] : []), el("td"), el("td", {textContent: "free"}), el("td"))] : [])));
  if (seeds.size > 1) $("br-table").append(el("caption", {className: "muted", textContent: "These benchmarks used different layouts or numbers of tests, so small differences mean nothing."}));

  const told = new Set(lines.filter((l) => !l.free && l.b.spec.how === "practise").map((l) => !!l.b.spec.must_write));
  if (told.size > 1) $("br-table").append(el("caption", {className: "muted", textContent: "These benchmarks gave the AIs different instructions: only some said that nothing but a program counts."}));

  const paid = lines.filter((l) => !l.free);
  $("br-charts").replaceChildren(...[costChart(paid), experienceChart(paid, taskKeys), startsChart(all, taskKeys)].filter(Boolean));
  $("br-sessions").replaceChildren(heads("Task", "Model and start", "Practice", "What it wrote", "Its program alone, no AI", "Said done, but wasn't"),
    el("tbody", {}, ...lines.filter((l) => l.b === benchmark).flatMap((l) => Object.entries(l.line.tasks).flatMap(([t, c]) => c.sessions.map((s) => {
      const p = s.practice, run = benchmark.runs[t];
      return el("tr", {}, el("th", {scope: "row", textContent: taskOf(t)}), el("td", {textContent: l.name}), el("td", {textContent: l.free ? "–" : `${s.repeat + 1}${s.again ? ", went back" : ""}`}),
        el("td", {}, !p ? "–" : run ? el("button", {className: "link", textContent: p.outcome, title: "See the practices", onclick: () => showRun(run)}) : s.program,
          p && !l.free ? el("small", {textContent: `${money(p.cost_usd)}, ${Math.round(p.wall_s / 60)} min${(p.layouts || []).length ? `, ${p.layouts.length} layouts` : ""}${p.reason === "budget" ? ", ended at its cost limit" : ""}${(p.known || []).length ? `, started with ${p.known.join(", ")}` : ""}`}) : null),
        el("td", {}, !p ? "–" : s.program ? `${s.ok} of ${s.tests}` : "no program: counts as 0", s.kept == null ? null : el("small", {textContent: s.kept ? "good enough to keep" : "not good enough to keep"})),
        el("td", {textContent: s.tests ? `${s.false_successes} of ${s.tests}` : "–"}));
    })))));
  $("br-skills").replaceChildren(...lines.filter((l) => l.b === benchmark).flatMap((l) => Object.entries(l.line.tasks).flatMap(([t, c]) => c.sessions.flatMap((s) => (s.skills || []).map((k) =>
    el("details", {}, el("summary", {textContent: `${taskOf(t)}, ${l.name}${l.free ? "" : `, ${s.repeat + 1}`}: ${k.name}${k.code ? " (with a program)" : ""}`}), el("pre", {textContent: k.note || ""}), k.code ? el("pre", {textContent: k.code}) : null))))));
  if (!$("br-skills").children.length) $("br-skills").append(el("p", {className: "muted", textContent: "Nothing yet."}));
}

// ---- charts ----

const COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];
const look = (i) => ({color: COLORS[i] || "var(--muted)", shape: i % 4});         // never the color alone: every series has a shape and a name
function mark(x, y, {color, shape}, r = 6) {
  const d = [`M${x - r},${y}a${r},${r} 0 1,0 ${2 * r},0a${r},${r} 0 1,0 ${-2 * r},0`, `M${x - r},${y - r}h${2 * r}v${2 * r}h${-2 * r}z`, `M${x},${y - r * 1.25}l${r * 1.25},${r * 2.2}h${-2.5 * r}z`, `M${x},${y - r * 1.35}l${r * 1.35},${r * 1.35}l${-r * 1.35},${r * 1.35}l${-r * 1.35},${-r * 1.35}z`][shape];
  return svg("path", {d, fill: color, stroke: "var(--card)", "stroke-width": 2});
}
function words(x, y, text, more = {}) { const node = svg("text", {x, y, ...more}); node.textContent = text; return node; }
function legend(items) {
  return el("div", {className: "legend"}, ...items.map(([name, style]) => { const box = svg("svg", {viewBox: "0 0 14 14", "aria-hidden": "true"}); box.append(mark(7, 7, style, 5)); return el("span", {}, box, name); }));
}
const nice = (most) => { const p = 10 ** Math.floor(Math.log10(most || 1)); return [1, 2, 2.5, 5, 10].map((s) => s * p).find((s) => s * 4 >= most) || most / 4; };
// a chart's frame: axes with grid lines; returns {box, X, Y}
function frame(label, {w = 640, h = 300, left = 46, right = 20, most, unit, xs}) {
  const top = 14, bottom = 40, box = svg("svg", {viewBox: `0 0 ${w} ${h}`, class: "chart", role: "img", "aria-label": label}), step = nice(most), end = unit === "%" ? 1 : step * Math.max(1, Math.ceil(most / step - 1e-9));
  const Y = (v) => h - bottom - v / end * (h - top - bottom);
  for (let i = 0, ticks = unit === "%" ? 4 : Math.round(end / step); i <= ticks; i++) {
    const v = end * i / ticks;
    box.append(svg("line", {x1: left, x2: w - right, y1: Y(v), y2: Y(v), class: "grid"}), words(left - 8, Y(v) + 4, unit === "%" ? percent(v) : step < 1 ? `$${v.toFixed(2)}` : `$${+v.toFixed(2)}`, {"text-anchor": "end"}));
  }
  const X = xs ? (i) => left + (i + 0.5) * (w - left - right) / xs.length : null;
  if (xs) xs.forEach((name, i) => box.append(words(X(i), h - bottom + 20, name, {"text-anchor": "middle"})));
  return {box, X, Y, w, h, left, right, bottom};
}
const wide = (box) => el("div", {className: "scroll"}, box);
function figure(title, note, ...parts) { return el("figure", {}, el("figcaption", {textContent: title}), el("p", {className: "muted", textContent: note}), ...parts); }

// success against cost, a dot per model and start; the line joins those that nothing cheaper beats
function costChart(lines) {
  const dots = lines.filter((l) => l.line.mean != null && l.line.cost_usd != null).map((l) => ({...l, x: l.line.cost_usd, y: l.line.mean, tasks: Object.entries(l.line.tasks).filter(([, c]) => c.mean != null).map(([t]) => t)}));
  if (!dots.length) return null;
  const same = new Set(dots.map((d) => d.tasks.join())).size === 1, w = 640, right = 24, {box, Y, h, left, bottom} = frame("Success against cost", {w, right, most: 1, unit: "%"});
  const most = Math.max(...dots.map((d) => d.x)) * 1.15 || 1, step = nice(most), X = (v) => left + v / most * (w - left - right);
  for (let v = 0; v <= most + 1e-9; v += step) box.append(words(X(v), h - bottom + 20, step < 1 ? `$${v.toFixed(2)}` : `$${+v.toFixed(2)}`, {"text-anchor": "middle"}));
  box.append(words((left + w - right) / 2, h - 4, "cost of a practice, on average", {"text-anchor": "middle"}));
  const kinds = [...new Set(dots.map((d) => d.tool))];
  if (same && dots.length > 1) {
    const best = [];
    for (const d of [...dots].sort((a, b) => a.x - b.x || b.y - a.y)) if (!best.length || d.y > best[best.length - 1].y) best.push(d);
    if (best.length > 1) box.append(svg("polyline", {points: best.map((d) => `${X(d.x)},${Y(d.y)}`).join(" "), class: "frontier"}));
  }
  dots.sort((a, b) => b.y - a.y || a.x - b.x);
  const styles = dots.map((d) => look(kinds.indexOf(d.tool))), text = (d) => d.name + (same ? "" : `: ${d.tasks.map(shortTask).join(", ")}`);
  dots.forEach((d, i) => {
    const x = X(d.x), y = Y(d.y), hit = svg("circle", {cx: x, cy: y, r: 15, class: "hit"});
    tip(hit, `${text(d)}: ${percent(d.y)} for ${money(d.x)} a practice (${d.from})`);
    box.append(mark(x, y, styles[i], 10), words(x, y + (styles[i].shape === 2 ? 6 : 4), i + 1, {"text-anchor": "middle", class: "in"}), hit);
  });
  const key = el("ol", {className: "key"}, ...dots.map((d) => el("li", {textContent: `${text(d)}: ${percent(d.y)}, ${money(d.x)}`})));
  return figure("Success against cost", `Up and to the left is better.${same ? dots.length > 1 ? " The dashed line joins those that nothing cheaper beats." : "" : " Careful: these dots are not all for the same tasks."}`,
    ...(kinds.length > 1 ? [legend(kinds.map((k, i) => [k, look(i)]))] : []), wide(box), key);
}

// what a practice cost, task after task: does it get cheaper when skills are kept?
function experienceChart(lines, taskKeys) {
  const series = lines.filter((l) => taskKeys.filter((t) => l.line.tasks[t] && l.line.tasks[t].cost_usd != null).length > 1);
  if (!series.length || !lines.some((l) => l.b.spec.conditions.some((c) => c.keep))) return null;
  const most = Math.max(...series.flatMap((l) => taskKeys.map((t) => (l.line.tasks[t] || {}).cost_usd || 0)));
  const {box, X, Y} = frame("Cost per task, in the order the tasks were done", {most, unit: "$", xs: taskKeys.map(shortTask), left: 52});
  series.forEach((l, i) => {
    const style = look(i), dots = taskKeys.map((t, n) => [n, (l.line.tasks[t] || {}).cost_usd, t]).filter(([, v]) => v != null);
    box.append(svg("polyline", {points: dots.map(([n, v]) => `${X(n)},${Y(v)}`).join(" "), fill: "none", stroke: style.color, "stroke-width": 2}));
    for (const [n, v, t] of dots) { const hit = svg("circle", {cx: X(n), cy: Y(v), r: 14, class: "hit"}); tip(hit, `${l.name}, ${taskOf(t)}: ${money(v)} a practice, ${percent(l.line.tasks[t].mean || 0)} success`); box.append(mark(X(n), Y(v), style), hit); }
  });
  return figure("Cost per task, with experience", "The tasks from left to right in the order they were done. If keeping skills helps, its line falls below the other.", legend(series.map((l, i) => [l.name, look(i)])), wide(box));
}

// success by what it started with: do skills carry over?
function startsChart(all, taskKeys) {
  const mine = all.filter((b) => b.spec.how !== "test" && b.spec.conditions.length > 1);
  if (!mine.length) return null;
  const models = [...new Set(mine.flatMap((b) => b.spec.models))], charts = mine.flatMap((b) => b.spec.tasks.map((t) => {
    const xs = b.spec.conditions.map((c) => c.name.length > 24 ? `${c.name.slice(0, 23)}…` : c.name), {box, X, Y} = frame(`${taskOf(t)}: success by what it started with`, {w: 420, h: 240, most: 1, unit: "%", xs});
    let any = false;
    b.spec.models.forEach((m, i) => {
      const style = look(models.indexOf(m)), shift = (i - (b.spec.models.length - 1) / 2) * 18;
      const cells = b.spec.conditions.map((c) => b.lines.find((l) => l.model === m && l.condition === c.name).tasks[t]), points = cells.map((c, n) => [X(n) + shift, middle(c), c, n]).filter(([, v]) => v != null);
      if (points.length) any = true;
      box.append(svg("polyline", {points: points.map(([x, v]) => `${x},${Y(v)}`).join(" "), fill: "none", stroke: style.color, "stroke-width": 2}));
      for (const [x, v, c, n] of points) {
        for (const s of c.sessions) if (s.score != null && !s.again) box.append(svg("circle", {cx: x + 9, cy: Y(s.score), r: 2.5, fill: style.color, opacity: 0.6}));
        const hit = svg("circle", {cx: x, cy: Y(v), r: 14, class: "hit"});
        tip(hit, `${oneName(m)}, ${b.spec.conditions[n].name}: ${percent(v)} on average, from ${percent(c.low)} to ${percent(c.high)}`);
        box.append(mark(x, Y(v), style), words(x - 11, Y(v) + (v > 0.9 ? 16 : -9), percent(v), {"text-anchor": "end", class: "name"}), hit);
      }
    });
    return any ? el("div", {}, el("small", {textContent: taskOf(t)}), box) : null;
  }).filter(Boolean));
  return charts.length ? figure("Success by what it started with", "Large marks are averages, small dots the single practices. If skills carry over, the line rises.",
    ...(models.length > 1 ? [legend(models.map((m, i) => [oneName(m), look(i)]))] : []), el("div", {className: "charts"}, ...charts)) : null;
}

loadLibrary().then(poll);

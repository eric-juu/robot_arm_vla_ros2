// The simulator's scene menu, "Connect AI" and Experiments tab. Loaded after k1_web's app.js, whose `$` it uses.
// Everything is asked of the local server (k1_agent/studio.py).

const VARY = {      // setting -> [label, unit shown, what the page's number is multiplied by for the file, step]
  position_mm: ["Position", "mm", 1, 0.5],
  angle_deg: ["Angle", "degrees", 1, 1],
  light: ["Brightness", "%", 0.01, 5],
  motors: ["Motor strength", "%", 0.01, 5],
  friction: ["Motor friction", "%", 0.01, 5],
  stylus_mm: ["Stylus off center", "mm", 1, 0.1],
};
const WHO = {taught: "saved poses", exact: "perfect sight", ai: "AI"};
let studio = null;          // the last /studio/state
let lab = null;             // the last /studio/experiments
let editing = null;         // id of the experiment in the form, null = a new one
let shownResult = null;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}

async function call(path, data) {
  const response = await fetch(`/studio/${path}`, data === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error || answer.detail || `the simulator answered ${response.status}`);
  return answer;
}
const act = (action, data = {}) => call(`do/${action}`, data);

// ---- tabs ----

function showTab(name) {
  document.querySelector("main").hidden = name !== "control";
  $("experiments").hidden = name !== "experiments";
  for (const tab of ["control", "experiments"]) $(`tab-${tab}`).setAttribute("aria-selected", tab === name);
  if (name === "experiments") loadLab();
}
$("tab-control").addEventListener("click", () => showTab("control"));
$("tab-experiments").addEventListener("click", () => showTab("experiments"));

// ---- state ----

let runWasOn = false;
async function poll() {
  try {
    studio = await call("state");
    renderState();
  } catch (e) { /* the server is restarting; the badge at the top says so */ }
  setTimeout(poll, 700);
}

function renderState() {
  const run = studio.run, on = run.state === "running";
  if (!$("scene").options.length) $("scene").replaceChildren(...Object.entries(studio.scenes).map(([k, v]) => new Option(v, k)));
  if (document.activeElement !== $("scene") || on) $("scene").value = studio.scene;
  $("scene").disabled = on;

  const status = $("run-status");
  const text = !on ? (run.error ? `Stopped: ${run.error}` : run.replayed ? `Replay ended: ${run.replayed}` : "")
    : run.replay ? `Running: ${run.name}` : `Running: ${run.name}, ${run.rows.length} of ${run.trials} trials done`;
  if (status.dataset.text !== text || status.dataset.on !== String(on)) {
    status.dataset.text = text;
    status.dataset.on = on;
    status.className = run.error ? "error" : "muted";
    status.replaceChildren(text + " ");
    if (on) status.append(el("button", {textContent: "Stop", onclick: () => act("cancel")}));
  }
  $("x-run").disabled = on;
  document.querySelectorAll(".replay").forEach((b) => { b.disabled = on; });
  if (runWasOn && !on) loadLab().then(() => { if (run.result) showResult(run.result); });
  runWasOn = on;

  const connected = studio.ai.models.length;
  $("ai-open").textContent = connected ? "AI connected" : "Connect AI";
  if ($("ai-dialog").open) renderAi();
  const models = studio.ai.models.join("\n");
  if ($("x-model").dataset.models !== models) {
    const picked = $("x-model").value;
    $("x-model").dataset.models = models;
    $("x-model").replaceChildren(...(connected ? studio.ai.models.map((m) => new Option(m, m)) :
      [new Option("none connected: press Connect AI", "")]));
    if (studio.ai.models.includes(picked)) $("x-model").value = picked;
  }
}

$("scene").addEventListener("change", async () => {
  try { await act("scene", {scene: $("scene").value}); } catch (e) { alert(e.message); }
  $("scene").blur();
});

// ---- connect AI ----

let aiKey = "";
function renderAi() {
  const key = JSON.stringify(studio.ai);
  if (key === aiKey) return;
  aiKey = key;
  $("ai-error").textContent = studio.ai.error;
  $("ai-accounts").replaceChildren(...studio.ai.accounts.map((a) => {
    const info = a.signing_in ? "Finish signing in, in the window that opened." :
      a.connected ? `Connected${a.detail ? `, ${a.detail}` : ""}` : a.installed ? a.detail || "Not signed in" :
      a.detail || "Its app isn't installed on this computer";
    const link = a.signing_in && a.url ? el("a", {href: a.url, target: "_blank", rel: "noopener", textContent: "No window? Open the sign-in page"}) :
      !a.installed && !a.detail ? el("a", {href: a.install, target: "_blank", rel: "noopener", textContent: "How to install it"}) : null;
    const button = a.signing_in ? el("button", {textContent: "Cancel", onclick: () => doAi("cancel-login", {provider: a.id})}) :
      a.installed && !a.connected ? el("button", {className: "primary", textContent: "Sign in", onclick: () => doAi("login", {provider: a.id})}) : null;
    return el("div", {className: "account"}, el("div", {}, el("b", {textContent: a.label}), el("br"),
      el("span", {className: a.connected ? "" : "muted", textContent: info}), link ? el("br") : null, link), button);
  }));
  if ($("ai-keys").contains(document.activeElement) && document.activeElement.value) return;     // don't wipe a key being typed
  $("ai-keys").replaceChildren(...studio.ai.keys.map((k) => {
    const input = el("input", {type: "password", id: `key-${k.id}`, autocomplete: "off", disabled: k.set,
      placeholder: k.set ? "set" : "paste a key"});
    return el("form", {className: "key", onsubmit: (e) => {
      e.preventDefault();
      doAi("key", {provider: k.id, key: k.set ? "" : input.value});
      input.value = "";
      input.blur();
    }}, el("label", {htmlFor: input.id, textContent: k.label}), input, el("button", {textContent: k.set ? "Remove" : "Use"}));
  }));
}

async function doAi(action, data) {
  try { await act(action, data); aiKey = ""; } catch (e) { $("ai-error").textContent = e.message; }
}
$("ai-open").addEventListener("click", () => { aiKey = ""; $("ai-dialog").showModal(); if (studio) renderAi(); });
$("ai-close").addEventListener("click", () => $("ai-dialog").close());
$("ai-refresh").addEventListener("click", () => doAi("refresh"));
// app.js turns Space and Esc into STOP everywhere; typing in these fields must not
for (const id of ["ai-dialog", "x-form"]) {
  $(id).addEventListener("keydown", (e) => { if (e.key !== "Escape") e.stopPropagation(); });
}

// ---- the form ----

$("x-vary").replaceChildren(...Object.entries(VARY).map(([k, [label, unit, , step]]) =>
  el("label", {className: "field"}, `${label} (± ${unit})`, el("input", {id: `v-${k}`, type: "number", min: 0, step, value: 0}))));

function taskChanged() {
  const [scene, target] = $("x-task").value.split("/");
  const old = Object.values(lab.prompts).some((p) => p.split("{target}").every((part) => $("x-prompt").value.includes(part)));
  if (old || !$("x-prompt").value) $("x-prompt").value = lab.prompts[scene].replace("{target}", target);
  $("v-stylus_mm").disabled = scene !== "sophia";
}
function whoChanged() {
  const ai = $("x-who").value === "ai";
  $("x-ai").hidden = !ai;
  $("x-trials").max = ai ? lab.max_ai_trials : lab.max_trials;
  if (ai && +$("x-trials").value > lab.max_ai_trials) $("x-trials").value = 5;
}
$("x-task").addEventListener("change", taskChanged);
$("x-who").addEventListener("change", whoChanged);

function openForm(id) {
  const spec = id ? lab.experiments.find((e) => e.id === id) :
    {name: "", scene: "sophia", target: "rst", who: "taught", trials: 20, seed: 1, vary: {position_mm: 2, angle_deg: 2}};
  editing = id;
  shownResult = null;
  $("x-title").textContent = id ? "Experiment" : "New experiment";
  $("x-name").value = spec.name;
  $("x-task").value = `${spec.scene}/${spec.target}`;
  $("x-who").value = spec.who;
  $("x-trials").value = spec.trials;
  $("x-seed").value = spec.seed;
  $("x-prompt").value = spec.prompt || "";
  if (spec.model) $("x-model").value = spec.model;
  for (const [k, [, , factor]] of Object.entries(VARY)) {
    $(`v-${k}`).max = lab.limits[k] / factor;
    $(`v-${k}`).value = +((spec.vary[k] || 0) / factor).toFixed(3);
  }
  $("x-error").textContent = "";
  $("x-delete").hidden = !id;
  taskChanged();
  whoChanged();
  show("x-form");
  renderLists();
}

function readForm() {
  const [scene, target] = $("x-task").value.split("/"), vary = {};
  for (const [k, [, , factor]] of Object.entries(VARY)) {
    const value = +$(`v-${k}`).value * factor;
    if (value && !(k === "stylus_mm" && scene !== "sophia")) vary[k] = +value.toFixed(6);
  }
  const spec = {version: 1, name: $("x-name").value, scene, target, who: $("x-who").value,
    trials: +$("x-trials").value, seed: +$("x-seed").value, vary};
  if (spec.who === "ai") Object.assign(spec, {model: $("x-model").value, prompt: $("x-prompt").value});
  return spec;
}

async function save() {
  $("x-error").textContent = "";
  if (!$("x-form").reportValidity()) return false;
  try {
    editing = (await act("save", {id: editing, experiment: readForm()})).id;
    await loadLab();
    return true;
  } catch (e) { $("x-error").textContent = e.message; return false; }
}
$("x-save").addEventListener("click", async () => { if (await save()) openForm(editing); });
$("x-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const spec = readForm();
  if (spec.who === "ai" && !confirm(`Run ${spec.trials} trial(s) with ${spec.model || "an AI"}? This uses your plan's limits or API credit.`)) return;
  if (!await save()) return;
  try {
    await act("run", {id: editing});
    if (spec.who === "ai") showTab("control");      // it happens live
  } catch (err) { $("x-error").textContent = err.message; }
});
$("x-delete").addEventListener("click", async () => {
  if (!confirm("Delete this experiment? Its results stay.")) return;
  await act("delete", {kind: "experiments", id: editing});
  await loadLab();
  show("x-empty");
});
function download(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], {type: "application/json"}));
  el("a", {href: url, download: `${name.replace(/[^\w-]+/g, "-") || "experiment"}.json`}).click();
  URL.revokeObjectURL(url);
}
$("x-export").addEventListener("click", () => download(readForm().name, readForm()));
$("x-new").addEventListener("click", () => openForm(null));
$("x-import").addEventListener("click", () => $("x-file").click());
$("x-file").addEventListener("change", async () => {
  try {
    const spec = JSON.parse(await $("x-file").files[0].text());
    const {id} = await act("save", {experiment: spec.experiment || spec});
    await loadLab();
    openForm(id);
  } catch (e) { alert(`That file can't be used: ${e.message}`); }
  $("x-file").value = "";
});

// ---- lists and results ----

function show(id) {
  for (const part of ["x-form", "r-view", "x-empty"]) $(part).hidden = part !== id;
}
const percent = (v) => `${Math.round(v * 100)}%`;

async function loadLab() {
  lab = await call("experiments");
  const names = {tabletop: () => "Pick up the red block", sophia: (t) => `Press ${t.toUpperCase().replace("_", " ")}`};
  if (!$("x-task").options.length) $("x-task").replaceChildren(...Object.entries(lab.targets).flatMap(([scene, targets]) =>
    targets.map((t) => new Option(names[scene](t), `${scene}/${t}`))));
  renderLists();
}

function renderLists() {
  $("x-list").replaceChildren(...lab.experiments.map((e) => el("li", {}, el("button", {onclick: () => openForm(e.id),
    ariaCurrent: String(!$("x-form").hidden && e.id === editing)}, e.name,
    el("small", {textContent: `${e.trials} trials, ${WHO[e.who]}`})))));
  $("r-list").replaceChildren(...lab.results.map((r) => el("li", {}, el("button", {onclick: () => showResult(r.id),
    ariaCurrent: String(r.id === shownResult)}, r.experiment.name,
    el("small", {textContent: `${r.summary.ok} of ${r.summary.trials}, ${WHO[r.experiment.who]}, ${r.finished}`})))));
  if (!lab.results.length) $("r-list").append(el("li", {className: "muted", textContent: "none yet"}));
}

const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attributes, text) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  if (text) node.textContent = text;
  return node;
}

// each trial at the place the board or block was moved to, as the wrist camera sees it: away from the arm is up
function plot(rows, limit) {
  const size = 300, half = size / 2, scale = (half - 24) / limit;
  const box = svg("svg", {viewBox: `0 0 ${size} ${size}`, class: "plot", role: "img", "aria-label": "where each trial was, and whether it worked"});
  box.append(svg("line", {x1: 10, x2: size - 10, y1: half, y2: half, class: "axis"}), svg("line", {y1: 10, y2: size - 10, x1: half, x2: half, class: "axis"}),
    svg("text", {x: size - 10, y: half + 14, "text-anchor": "end"}, `${limit} mm right`), svg("text", {x: half + 5, y: 14}, `${limit} mm away`));
  for (const r of rows) {
    const x = half - r.change.y * 1000 * scale, y = half - r.change.x * 1000 * scale;
    const mark = r.ok ? svg("circle", {cx: x, cy: y, r: 4, class: "ok"}) :
      svg("path", {d: `M${x - 4} ${y - 4}l8 8m0 -8l-8 8`, class: "miss"});
    mark.append(svg("title", {}, `trial ${r.trial + 1}: ${r.outcome}`));
    box.append(mark);
  }
  return box;
}

async function showResult(id) {
  let r;
  try { r = await call(`results/${id}`); } catch (e) { alert(e.message); return; }
  shownResult = id;
  const spec = r.experiment, s = r.summary, ai = spec.who === "ai";
  const outcomes = {};
  for (const row of r.rows) if (!row.ok) outcomes[row.outcome] = (outcomes[row.outcome] || 0) + 1;
  const misses = Object.entries(outcomes).map(([k, n]) => `${k}: ${n}`).join(", ");
  const varied = Object.entries(spec.vary).map(([k, v]) => `${VARY[k][0].toLowerCase()} ±${+(v / VARY[k][2]).toFixed(2)} ${VARY[k][1]}`).join(", ");
  const force = Math.max(0, ...r.rows.map((row) => row.force || 0));
  const head = ["Trial", "Outcome", "Moved", "Turned", ...(ai ? ["AI said", "Time"] : [""])];
  $("r-view").replaceChildren(...[
    el("h2", {textContent: spec.name}),
    el("p", {className: "score", textContent: `${s.ok} of ${s.trials} worked`}),
    el("p", {textContent: `${percent(s.ok / s.trials)}. With this many trials, the true rate is likely between ${percent(s.low)} and ${percent(s.high)}.`}),
    el("p", {className: "muted", textContent: [`${ai ? spec.model : WHO[spec.who]}; ${spec.scene === "sophia" ? `button ${spec.target}` : "red block"}; ${varied || "nothing varied"}`,
      misses && `Failures: ${misses}`, force && `Hardest press: ${force} N`, r.note].filter(Boolean).join(". ")}),
    spec.vary.position_mm ? plot(r.rows, spec.vary.position_mm) : null,
    spec.vary.position_mm ? el("p", {className: "muted", textContent: "Where it was moved to. Dot: worked. Cross: failed."}) : null,
    el("div", {className: "scroll"}, el("table", {className: "trials"},
      el("thead", {}, el("tr", {}, ...head.map((h) => el("th", {textContent: h})))),
      el("tbody", {}, ...r.rows.map((row) => el("tr", {}, el("td", {textContent: row.trial + 1}), el("td", {textContent: row.ok ? "worked" : row.outcome}),
        el("td", {textContent: `${(Math.hypot(row.change.x, row.change.y) * 1000).toFixed(1)} mm`}),
        el("td", {textContent: `${(row.change.yaw * 180 / Math.PI).toFixed(1)}°`}),
        ...(ai ? [el("td", {textContent: `${row.claimed ? "success" : "failure"}: ${row.summary}`}), el("td", {textContent: `${row.seconds} s`})] :
          [el("td", {}, el("button", {className: "replay", textContent: "Watch", onclick: () => replay(id, row.trial)}))])))))),
    el("p"), el("div", {className: "row wrap"},
      el("button", {textContent: "Export", onclick: () => download(`${spec.name} results`, r)}),
      el("button", {textContent: "Delete", onclick: async () => {
        if (!confirm("Delete these results?")) return;
        await act("delete", {kind: "results", id});
        shownResult = null;
        await loadLab();
        show("x-empty");
      }}))].filter(Boolean));
  show("r-view");
  renderLists();
}

async function replay(id, trial) {
  try { await act("replay", {id, trial}); showTab("control"); } catch (e) { alert(e.message); }
}

poll();

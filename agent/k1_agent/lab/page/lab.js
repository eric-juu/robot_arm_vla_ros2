// The Lab's page. Everything is asked of the local server (k1_agent/lab/server.py).

const $ = (id) => document.getElementById(id);
const VARY = {      // setting -> [label, unit shown, what the page's number is multiplied by for the file, step]
  position_mm: ["Position", "mm", 1, 0.5],
  angle_deg: ["Angle", "degrees", 1, 1],
  light: ["Brightness", "%", 0.01, 5],
  motors: ["Motor strength", "%", 0.01, 5],
  friction: ["Motor friction", "%", 0.01, 5],
  stylus_mm: ["Stylus off center", "mm", 1, 0.1],
};
const BASELINES = {taught: ["Saved poses", "no AI, free: repeats recorded moves, blind"], exact: ["Perfect sight", "no AI, free: the best that seeing could do"]};
const TOOLS = {"claude-code": "Claude Code", codex: "Codex", antigravity: "Antigravity", anthropic: "API", openai: "API", gemini: "API"};
let library = null, state = null, editing = null, shown = null, run = null, picked = null, extra = [], wasBusy = false;
let benchRun = null;                                    // the self-running test on show
let job = null;                                          // the job on show
let learning = null;                                     // the learning run on show
let repeated = null;                                     // the repeated practice on show
let suiteForm = false, tasks = [], suiteRun = null;     // the form edits a suite, its tasks; the suite's run on show

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}
async function call(path, data) {
  const response = await fetch(`/api/${path}`, data === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error || answer.detail || `the Lab answered ${response.status}`);
  return answer;
}
const act = (action, data = {}) => call(`do/${action}`, data);
const isAi = (model) => !BASELINES[model];
const percent = (v) => `${Math.round(v * 100)}%`;
const money = (v) => v == null ? "–" : v < 0.1 ? `$${v.toFixed(3)}` : `$${v.toFixed(2)}`;

// claude-code:claude-opus-5-6@high -> ["Opus 5.6 (high)", "Claude Code"]
function names(model) {
  if (BASELINES[model]) return [BASELINES[model][0], "no AI"];
  const [, provider, id, effort] = model.match(/^([^:]+):([^@]+)@?(.*)$/);
  const claude = id.match(/^claude-([a-z]+)-(\d+)-(\d+)/);
  const name = claude ? `${claude[1][0].toUpperCase()}${claude[1].slice(1)} ${claude[2]}.${claude[3]}` :
    /^gemini-/.test(id) ? id.split("-").map((w) => w[0].toUpperCase() + w.slice(1)).join(" ") : id;
  return [name + (effort ? ` (${effort})` : ""), TOOLS[provider] || provider];
}
const oneName = (model) => names(model)[0];
const taskName = (scene, target) => scene === "sophia" ? `Press ${target.split("+").map((b) => b.toUpperCase().replace("_", " ")).join(", then ")} on the Sophia Lake` : target === "red_on_blue" ? "Stack the red block on the blue one" : target === "red_on_blue_on_green" ? "Build a tower: green, blue, then red" : target === "rescue_chip" ? "Bring a frozen chip back" : target === "blocks_in_a_row" ? "Take the tower apart into a row" : "Pick up the red block";

// ---- state ----

async function poll() {
  try {
    state = await call("state");
    if (state.models && $("models").dataset.known !== JSON.stringify(state.models)) renderModels(checkedModels());
    const lab = state.lab, busy = lab.state !== "idle";
    $("stop").hidden = !busy;
    $("stop").disabled = lab.state === "stopping";
    $("status").className = lab.error ? "error" : "muted";
    $("status").textContent = busy ? (lab.state === "stopping" ? "Stopping…" : lab.replay ? "Showing a trial again" : "Running") :
      lab.error ? `Stopped: ${lab.error}` : "";
    if (busy !== wasBusy) await loadLibrary();
    if (suiteRun && !$("suite-result").hidden && (busy && lab.suite === suiteRun.id || wasBusy && !busy && lab.last_suite === suiteRun.id)) await showSuite(suiteRun.id, true);
    if (shown && run && run.suite && (busy && lab.suite === run.suite || wasBusy && !busy && lab.last_suite === run.suite)) await showRun(shown, true);
    if (shown && ((busy || wasBusy) && lab.run === shown || wasBusy && !busy && shown === lab.last)) await showRun(shown, true);
    if (benchRun && !$("bench-result").hidden && (busy && lab.bench === benchRun.id || wasBusy && !busy && lab.last_bench === benchRun.id)) await showBench(benchRun.id, true);
    if (learning && !$("learning-result").hidden && (busy && lab.learning === learning.id || wasBusy && !busy && lab.last_learning === learning.id)) await showLearning(learning.id, true);
    if (repeated && !$("repeats-result").hidden && (busy && lab.repeats === repeated.id || wasBusy && !busy && lab.last_repeats === repeated.id)) await showRepeats(repeated.id, true);
    if (job && !$("job-result").hidden && (busy && lab.job === job.id || wasBusy && !busy && lab.last_job === job.id)) await showJob(job.id, true);
    updateRunButton();
    wasBusy = busy;
  } catch (e) {
    $("status").className = "error";
    $("status").textContent = "The Lab isn't answering. Is it still running in the terminal?";
  }
  setTimeout(poll, 1000);
}
$("stop").addEventListener("click", () => act("stop"));

async function loadLibrary() {
  library = await call("library");
  if (!$("task").options.length) {
    $("task").replaceChildren(...Object.entries(library.targets).flatMap(([scene, targets]) =>
      targets.map((t) => new Option(taskName(scene, t), `${scene}/${t}`))));
  }
  renderLists();
}

function renderLists() {
  const item = (title, detail, current, onclick) => el("li", {}, el("button", {onclick, ariaCurrent: String(current)}, title, el("small", {textContent: detail})));
  $("experiments").replaceChildren(...library.experiments.map((e) => item(e.name,
    `${e.trials} trials × ${e.models.length} model${e.models.length > 1 ? "s" : ""}`, !$("form").hidden && !suiteForm && e.id === editing, () => openForm(e))));
  $("suites").replaceChildren(...library.suites.map((s) => item(s.name,
    `${s.tasks.length} task${s.tasks.length > 1 ? "s" : ""} × ${s.trials} trials × ${s.models.length} model${s.models.length > 1 ? "s" : ""}`,
    !$("form").hidden && suiteForm && s.id === editing, () => openForm(s))));
  const onShow = !$("suite-result").hidden && suiteRun ? suiteRun.id : shown && run ? run.suite || shown : null;
  const runs = [...library.runs, ...library.suite_runs.map((r) => ({...r, isSuite: true}))].sort((a, b) => a.id < b.id ? 1 : -1);
  $("runs").replaceChildren(...runs.map((r) => item(r.name, `${r.started}, ${r.done === r.total ? "finished" : `${r.done} of ${r.total} trials`}`,
    r.id === onShow, () => r.isSuite ? showSuite(r.id) : showRun(r.id))));
  $("learnings").replaceChildren(...(library.learnings || []).map((r) => item(r.name, `${r.started}, ${r.finished ? "finished" : "not finished"}`,
    !$("learning-result").hidden && !!learning && learning.id === r.id, () => showLearning(r.id))));
  $("repeats").replaceChildren(...(library.repeats || []).map((r) => item(r.name, `${r.started}, ${oneName(r.model)}, ${r.finished ? "finished" : "not finished"}`,
    !$("repeats-result").hidden && !!repeated && repeated.id === r.id, () => showRepeats(r.id))));
  $("jobs").replaceChildren(...(library.jobs || []).map((j) => item(j.name, `${j.started}, ${oneName(j.model)}${j.teacher && j.teacher !== j.model ? ` with ${oneName(j.teacher)}` : ""}, ${j.status}`,
    !$("job-result").hidden && !!job && job.id === j.id, () => showJob(j.id))));
  $("benches").replaceChildren(...library.benches.map((b) => item(benchName(b), `${b.started}, ${b.status}`,
    !$("bench-result").hidden && !!benchRun && benchRun.id === b.id, () => showBench(b.id))));
  if (!runs.length) $("runs").append(el("li", {className: "muted", textContent: "none yet"}));
}
function show(id) { for (const part of ["form", "result", "suite-result", "bench-form", "bench-result", "learning-form", "learning-result", "repeats-form", "repeats-result", "job-form", "job-result", "failures", "empty"]) $(part).hidden = part !== id; }

// ---- designing ----

$("vary").replaceChildren(...Object.entries(VARY).map(([k, [label, unit, , step]]) =>
  el("label", {className: "field"}, `${label} (up to ± ${unit})`, el("input", {id: `v-${k}`, type: "number", min: 0, step, value: 0}))));

const checkedModels = () => [...$("models").querySelectorAll("input:checked")].map((i) => i.value);

function renderModels(checked) {
  const known = state && state.models || [], listed = known.map((m) => m.model);
  extra = [...new Set([...extra, ...checked])].filter((m) => isAi(m) && !listed.includes(m));
  $("models").dataset.known = JSON.stringify(known);
  const box = (value, title, detail, ready) => el("label", {className: "model"},
    el("input", {type: "checkbox", value, checked: checked.includes(value), disabled: !ready && !checked.includes(value)}),
    el("span", {}, title, el("small", {textContent: detail})));
  const own = extra.map((m) => {
    const account = state && state.accounts && state.accounts[m.split(":")[0]];
    return {model: m, ready: !!(account && account.ready), detail: account ? account.detail : "checking…"};
  });
  $("models").replaceChildren(...Object.entries(BASELINES).map(([k, [name, detail]]) => box(k, name, detail, true)),
    ...[...known, ...own].map((m) => box(m.model, names(m.model).join(" · "), m.detail, m.ready)),
    ...(state && state.models ? [] : [el("p", {className: "muted", textContent: "Checking which AIs are signed in…"})]));
  updateRunButton();
}
function updateRunButton() {
  if (!library) return;
  const models = checkedModels(), ai = models.filter(isAi).length, trials = (+$("trials").value || 0) * (suiteForm ? tasks.length : 1);
  $("trials").max = ai ? library.max_ai_trials : library.max_trials;
  $("ai-limits").hidden = $("ai-note").hidden = !ai;
  $("run").textContent = ai ? `Run (${ai * trials} AI trial${ai * trials === 1 ? "" : "s"})` : "Run";
  $("l-run").disabled = $("b-run").disabled = !!state && state.lab.state !== "idle";
  $("run").disabled = !models.length || suiteForm && !tasks.length || !!state && state.lab.state !== "idle";
}
$("form").addEventListener("input", updateRunButton);
$("add").addEventListener("click", () => {
  const model = $("other").value.trim();
  if (!/^(claude-code|codex|antigravity|anthropic|openai|gemini):[A-Za-z0-9][\w./@-]*$/.test(model)) {
    $("form-error").textContent = "Write it as provider:model, for example claude-code:sonnet. Providers: claude-code, codex, antigravity, anthropic, openai, gemini.";
    return;
  }
  $("form-error").textContent = "";
  $("other").value = "";
  renderModels([...checkedModels(), model]);
});
$("other").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("add").click(); } });
$("look").addEventListener("click", async () => { $("look").disabled = true; await act("look").catch(() => {}); $("look").disabled = false; });

let lastPrompt = "";
function taskChanged() {
  const [scene, target] = $("task").value.split("/"), standard = library.prompts[scene].replace("{target}", target);
  if (!$("prompt").value || $("prompt").value === lastPrompt) $("prompt").value = standard;
  lastPrompt = standard;
  $("v-stylus_mm").disabled = scene !== "sophia";
}
$("task").addEventListener("change", taskChanged);

const variation = (vary) => Object.entries(vary).map(([k, v]) => `${VARY[k][0].toLowerCase()} ±${+(v / VARY[k][2]).toFixed(2)} ${VARY[k][1]}`).join(", ") || "nothing varied";

function renderTasks() {
  $("tasks").replaceChildren(el("thead", {}, el("tr", {}, ...["Task", "Level", "What changes", ""].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...tasks.map((t, i) => el("tr", {}, el("th", {scope: "row"}, t.name, el("small", {textContent: taskName(t.scene, t.target)})),
      el("td", {textContent: t.level || "–"}), el("td", {textContent: variation(t.vary)}),
      el("td", {}, el("button", {type: "button", textContent: "Remove", ariaLabel: `Remove ${t.name} ${t.level}`, onclick: () => { tasks.splice(i, 1); renderTasks(); }}))))));
  $("add-task").replaceChildren(new Option(tasks.length >= library.max_tasks ? "This suite is full" : "Choose…", ""), ...library.experiments.map((e) => new Option(e.name, e.id)));
  $("add-task").disabled = tasks.length >= library.max_tasks;
  updateRunButton();
}
$("add-task").addEventListener("change", () => {
  const e = library.experiments.find((x) => x.id === $("add-task").value);
  if (!e) return;
  const own = e.prompt && e.prompt !== library.prompts[e.scene].replace("{target}", e.target);
  tasks.push({name: e.name, level: "", scene: e.scene, target: e.target, vary: e.vary, ...(own ? {prompt: e.prompt} : {})});
  renderTasks();
});

function openForm(spec) {
  suiteForm = !!spec.tasks;
  for (const part of document.querySelectorAll("[data-one]")) part.hidden = suiteForm;
  $("suite-tasks").hidden = !suiteForm;
  $("task-title").textContent = suiteForm ? "1. Tasks" : "1. Task";
  $("models-title").textContent = suiteForm ? "2. Models" : "3. Models";
  $("trials-label").textContent = suiteForm ? "Trials for each task and model" : "Trials for each model";
  editing = spec.id || null;
  shown = null;
  $("name").value = spec.name;
  $("trials").value = spec.trials;
  $("seed").value = spec.seed;
  $("max-cost").value = spec.max_cost_usd || 5;
  $("at-once").value = spec.at_once || 1;
  if (suiteForm) {
    tasks = [...spec.tasks];
    renderTasks();
  } else {
    $("task").value = `${spec.scene}/${spec.target}`;
    $("prompt").value = spec.prompt || "";
    lastPrompt = library.prompts[spec.scene].replace("{target}", spec.target);
    for (const [k, [, , factor]] of Object.entries(VARY)) {
      $(`v-${k}`).max = library.limits[k] / factor;
      $(`v-${k}`).value = +((spec.vary[k] || 0) / factor).toFixed(3);
    }
    taskChanged();
  }
  $("form-error").textContent = "";
  $("delete").hidden = !editing || !!spec.shared;
  $("save").textContent = spec.shared ? "Save a copy" : "Save";
  renderModels(spec.models);
  show("form");
  renderLists();
}
$("new").addEventListener("click", () => {
  openForm({name: "", scene: "sophia", target: "rst", trials: 5, seed: 1, vary: {position_mm: 5, angle_deg: 5}, models: ["taught", "exact"]});
  $("name").focus();
});
$("new-suite").addEventListener("click", () => {
  openForm({name: "", trials: 3, seed: 1, models: ["taught", "exact"], tasks: []});
  $("name").focus();
});

function readForm() {
  const models = checkedModels(), shared = {name: $("name").value, trials: +$("trials").value, seed: +$("seed").value, models,
    ...(models.some(isAi) ? {max_cost_usd: +$("max-cost").value, at_once: +$("at-once").value} : {})};
  if (suiteForm) return {version: 1, ...shared, tasks};
  const [scene, target] = $("task").value.split("/"), vary = {};
  for (const [k, [, , factor]] of Object.entries(VARY)) {
    const value = +(+$(`v-${k}`).value * factor).toFixed(6);
    if (value && !(k === "stylus_mm" && scene !== "sophia")) vary[k] = value;
  }
  return {version: 2, ...shared, scene, target, vary, ...(models.some(isAi) ? {prompt: $("prompt").value} : {})};
}
async function guarded(work) {
  $("form-error").textContent = "";
  try { await work(); } catch (e) { $("form-error").textContent = e.message; }
}
$("save").addEventListener("click", () => $("form").reportValidity() && guarded(async () => {
  const {id} = await act(suiteForm ? "save-suite" : "save", {id: editing, experiment: readForm()});
  await loadLibrary();
  openForm(library[suiteForm ? "suites" : "experiments"].find((e) => e.id === id));
}));
$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  $("run").disabled = true;
  guarded(async () => {
    const suite = suiteForm, {id} = await act(suite ? "run-suite" : "run", {experiment: readForm()});
    await loadLibrary();
    await (suite ? showSuite(id) : showRun(id));
  }).then(updateRunButton);
});
$("delete").addEventListener("click", () => confirm(`Delete this ${suiteForm ? "suite" : "experiment"}? Its runs stay.`) && guarded(async () => {
  await act(suiteForm ? "delete-suite" : "delete", {id: editing});
  show("empty");
  await loadLibrary();
}));
function download(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1) + "\n"], {type: "application/json"}));
  el("a", {href: url, download: `${name.toLowerCase().replace(/[^\w]+/g, "-").replace(/^-|-$/g, "") || "experiment"}.json`}).click();
  URL.revokeObjectURL(url);
}
$("export").addEventListener("click", () => download($("name").value, readForm()));
$("import").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", async () => {
  try {
    const data = JSON.parse(await $("file").files[0].text());
    const spec = data.experiment || (data.suite && data.suite.tasks ? data.suite : data), suite = !!spec.tasks;
    const {id} = await act(suite ? "save-suite" : "save", {experiment: spec});
    await loadLibrary();
    openForm(library[suite ? "suites" : "experiments"].find((e) => e.id === id));
  } catch (e) { alert(`That file can't be used: ${e.message}`); }
  $("file").value = "";
});

// ---- a run: live, compared, trial by trial ----

async function showRun(id, again) {
  const next = await call(`runs/${id}`);
  if (again && shown !== id) return;                // another one was opened meanwhile
  if (shown !== id) { picked = null; $("story").hidden = true; }
  const news = !run || run.id !== id || JSON.stringify([next.rows.length, next.note]) !== JSON.stringify([run.rows.length, run.note]);
  shown = id;
  run = next;
  show("result");
  renderRun(news || !again);
  if (!again) renderLists();
  else if (news) await loadLibrary();
}

function renderRun(news) {
  const spec = run.experiment, lab = state ? state.lab : {state: "idle"}, mine = lab.state !== "idle" && lab.run === run.id, active = mine && !lab.replay;
  $("r-name").textContent = spec.name;
  $("r-about").textContent = `${taskName(spec.scene, spec.target)}. ${spec.trials} trials per model; ${variation(spec.vary)}. Started ${run.started}.`;
  const unfinished = run.done < run.total;
  $("r-note").textContent = active ? `${run.done} of ${run.total} trials done.` :
    lab.replayed && lab.last === run.id ? `The replay ended: ${lab.replayed === "ok" ? "it worked" : lab.replayed}.` :
    unfinished && !run.job ? `Not finished: ${run.done} of ${run.total} trials.${run.note ? ` ${run.note[0].toUpperCase()}${run.note.slice(1)}.` : ""}` : "";
  renderLive($("live"), mine ? lab.live : lab.live ? lab.live.filter((w) => w.run === run.id) : []);
  const key = JSON.stringify([news && run.rows.length, run.note, active, lab.state, run.id]);
  if ($("r-actions").dataset.key === key) return;
  $("r-actions").dataset.key = key;

  const limited = /spending limit/.test(run.note);
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: (spec.max_cost_usd || 5) * 2, ariaLabel: "New spending limit in US$", style: "width: 90px"});
  $("r-actions").replaceChildren(...[
    run.suite ? el("button", {textContent: "Back to the suite", onclick: () => showSuite(run.suite)}) : null,
    run.repeats ? el("button", {textContent: "Back to the repeated practice", onclick: () => showRepeats(run.repeats)}) : null,
    run.learning ? el("button", {textContent: "Back to the learning run", onclick: () => showLearning(run.learning)}) : null,
    run.job ? el("button", {textContent: "Back to the job", onclick: () => showJob(run.job)}) : null,
    unfinished && !active && !run.suite && !run.learning && !run.repeats && !run.job ? el("button", {className: "primary", textContent: "Continue", disabled: lab.state !== "idle", onclick: async () => {
      try { await act("resume", {id: run.id, ...(limited ? {max_cost_usd: +limit.value} : {})}); } catch (e) { alert(e.message); }
    }}) : null,
    unfinished && !active && limited && !run.suite && !run.learning && !run.repeats && !run.job ? el("label", {className: "row"}, "with a new limit of $", limit) : null,
    active || run.learning || run.repeats || run.job ? null : el("button", {textContent: "Edit and run again", onclick: () => openForm({...spec})}),
    el("button", {textContent: "Export", onclick: () => download(`${spec.name} results`, run)}),
    mine || run.suite || run.learning || run.repeats || run.job ? null : el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this run and its pictures?")) return;
      try { await act("delete-run", {id: run.id}); } catch (e) { return alert(e.message); }
      shown = null;
      show("empty");
      await loadLibrary();
    }})].filter(Boolean));
  renderCompare($("compare"), run.models);
  renderGrid();
}

// ---- a suite's run: all tasks together, then task by task ----

async function showSuite(id, again) {
  const next = await call(`suite-runs/${id}`);
  if (again && ($("suite-result").hidden || suiteRun.id !== id)) return;
  shown = null;
  suiteRun = next;
  show("suite-result");
  renderSuite();
  if (!again) renderLists();
}

function renderSuite() {
  const s = suiteRun, suite = s.suite, lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.suite === s.id;
  const unfinished = s.done < s.total, limited = /spending limit/.test(s.note);
  $("s-name").textContent = suite.name;
  $("s-about").textContent = `${suite.tasks.length} tasks, ${suite.trials} trials for each task and model. Started ${s.started}.`;
  $("s-note").textContent = active ? `${s.done} of ${s.total} trials done.` : unfinished ?
    `Not finished: ${s.done} of ${s.total} trials, so the totals may not compare like with like.${s.note ? ` ${s.note[0].toUpperCase()}${s.note.slice(1)}.` : ""}` : "";
  renderLive($("s-live"), active ? lab.live : []);
  const key = JSON.stringify([s.id, s.done, s.note, active, lab.state, s.models]);
  if ($("s-actions").dataset.key === key) return;
  $("s-actions").dataset.key = key;
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: (suite.max_cost_usd || 5) * 2, ariaLabel: "New spending limit in US$", style: "width: 90px"});
  $("s-actions").replaceChildren(...[
    unfinished && !active ? el("button", {className: "primary", textContent: "Continue", disabled: lab.state !== "idle", onclick: async () => {
      try { await act("resume-suite", {id: s.id, ...(limited ? {max_cost_usd: +limit.value} : {})}); } catch (e) { alert(e.message); }
    }}) : null,
    unfinished && !active && limited ? el("label", {className: "row"}, "with a new limit of $", limit) : null,
    active ? null : el("button", {textContent: "Edit and run again", onclick: () => openForm({...suite})}),
    el("button", {textContent: "Export", onclick: () => download(`${suite.name} results`, s)}),
    active ? null : el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this suite's run, with every task's results and pictures?")) return;
      try { await act("delete-suite-run", {id: s.id}); } catch (e) { return alert(e.message); }
      suiteRun = null;
      show("empty");
      await loadLibrary();
    }})].filter(Boolean));
  renderCompare($("s-compare"), s.models);
  $("s-tasks").replaceChildren(el("thead", {}, el("tr", {}, el("th", {scope: "col", textContent: "Task"}), ...suite.models.map((m) => el("th", {scope: "col"}, oneName(m))))),
    el("tbody", {}, ...s.tasks.map((t) => el("tr", {}, el("th", {scope: "row"}, el("button", {onclick: () => showRun(t.run)}, t.name, t.level ? el("small", {textContent: t.level}) : null)),
      ...t.models.map((m) => el("td", {}, m.trials ? `${m.ok} of ${m.trials}` : "–", isAi(m.model) && m.trials ? el("small", {textContent: m.cost_per_success != null ? `${money(m.cost_per_success)} each` : m.ok ? "no cost reported" : "no success"}) : null))))));
}

const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attributes) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  return node;
}
// the measured success rate as a dot, the likely true rate as a line, on a scale from 0 to 100%
function range(m) {
  const x = (v) => 8 + v * 224, box = svg("svg", {viewBox: "0 0 240 30", class: "range", role: "img",
    "aria-label": `${m.ok} of ${m.trials} worked; the true rate is likely between ${percent(m.low)} and ${percent(m.high)}`});
  for (const v of [0, 0.5, 1]) box.append(svg("line", {x1: x(v), x2: x(v), y1: 0, y2: 30}));
  if (m.trials) box.append(svg("line", {x1: x(m.low), x2: x(m.high), y1: 15, y2: 15, class: "likely"}), svg("circle", {cx: x(m.ok / m.trials), cy: 15, r: 6}));
  if (m.trials) tip(box, `${oneName(m.model)}: ${percent(m.ok / m.trials)} worked. With ${m.trials} trials, the true rate is likely between ${percent(m.low)} and ${percent(m.high)}.`);
  return box;
}
function tip(node, text) {
  node.addEventListener("pointermove", (e) => {
    $("tip").textContent = text;
    $("tip").hidden = false;
    $("tip").style.left = `${Math.min(e.clientX + 14, innerWidth - $("tip").offsetWidth - 8)}px`;
    $("tip").style.top = `${Math.min(e.clientY + 14, innerHeight - $("tip").offsetHeight - 8)}px`;
  });
  node.addEventListener("pointerleave", () => { $("tip").hidden = true; });
}
const nameCell = (model) => { const [name, tool] = names(model); return el("th", {scope: "row"}, name, el("small", {textContent: tool})); };

function renderCompare(table, models) {
  $("tip").hidden = true;
  const th = (text, title = "") => el("th", {scope: "col", textContent: text, title});
  const scale = el("th", {scope: "col"}, "Success rate and its likely range", el("span", {className: "ticks"}, ...["0", "50", "100%"].map((t) => el("span", {textContent: t}))));
  const rows = models.flatMap((m) => {
    const ai = isAi(m.model), line = el("tr", {}, nameCell(m.model), el("td", {textContent: `${m.ok} of ${m.trials}`}), el("td", {}, range(m)),
      el("td", {textContent: ai && m.seconds != null ? `${Math.round(m.seconds)} s` : "–"}),
      el("td", {textContent: ai ? money(m.cost_usd) + (m.unpriced && m.cost_usd != null ? " +" : "") : "free", title: m.unpriced ? `${m.unpriced} trial(s) reported no cost` : ""}),
      el("td", {textContent: ai ? money(m.cost_per_success) : "free"}), el("td", {textContent: ai ? m.wrong_claims : "–"}));
    return m.problem ? [line, el("tr", {}, el("td", {colSpan: 7, className: "problem", textContent: `${oneName(m.model)} broke off: ${m.problem}`}))] : [line];
  });
  table.replaceChildren(el("thead", {}, el("tr", {}, th("Model"), th("Worked"), scale, th("Typical time", "median of its trials"),
    th("Cost", "at API prices, all its trials"), th("Cost per success"), th("Wrong claims", "trials where the AI's own verdict was wrong"))), el("tbody", {}, ...rows));
}

function renderGrid() {
  const spec = run.experiment, cells = new Map(run.rows.filter((r) => !r.error).map((r) => [`${r.model}|${r.trial}`, r]));
  const trials = Array.from({length: spec.trials}, (_, i) => i);
  $("grid-help").textContent = "✓ worked, ✕ failed. Click an AI's trial to read what it did, or a trial without AI to watch it again.";
  $("grid").replaceChildren(el("thead", {}, el("tr", {}, el("th", {textContent: "Trial"}), ...trials.map((t) => el("th", {scope: "col", textContent: t + 1})))),
    el("tbody", {}, ...spec.models.map((model) => el("tr", {}, nameCell(model), ...trials.map((t) => {
      const r = cells.get(`${model}|${t}`);
      if (!r) return el("td");
      const moved = `moved ${(Math.hypot(r.change.x, r.change.y) * 1000).toFixed(1)} mm, turned ${(r.change.yaw * 180 / Math.PI).toFixed(1)}°`;
      const text = `${oneName(model)}, trial ${t + 1}: ${r.ok ? "worked" : r.outcome}; ${moved}`;
      const button = el("button", {className: r.ok ? "ok" : "miss", textContent: r.ok ? "✓" : "✕", ariaLabel: text, onclick: () => pickTrial(r)});
      button.dataset.trial = `${model}|${t}`;
      button.setAttribute("aria-pressed", picked === button.dataset.trial);
      tip(button, text);
      return el("td", {}, button);
    })))));
}

async function pickTrial(r) {
  if (!isAi(r.model)) {
    try { await act("replay", {id: run.id, model: r.model, trial: r.trial}); $("result").scrollIntoView(); } catch (e) { alert(e.message); }
    return;
  }
  picked = `${r.model}|${r.trial}`;
  for (const b of $("grid").querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.trial === picked);
  const at = `model=${encodeURIComponent(r.model)}&trial=${r.trial}`, id = run.id;
  const {steps} = await call(`runs/${id}/steps?${at}`);
  if (id !== shown) return;
  const reasons = {timeout: "It ran out of time.", no_done: "It ended without a verdict.", max_turns: "It used up its turns."};
  $("story").replaceChildren(el("h3", {textContent: `${oneName(r.model)}, trial ${r.trial + 1}: ${r.ok ? "worked" : r.outcome}`}),
    el("p", {textContent: `${r.reason === "done" ? `It said it ${r.claimed ? "succeeded" : "failed"}` : reasons[r.reason] || "How it ended"}: ${r.said || "nothing"}`}),
    el("p", {className: "muted", textContent: [`${Math.round(r.wall_s)} s`, money(r.cost_usd), r.force != null ? `hardest press ${r.force} N` : null, r.bumps ? `bumped into other parts: ${r.bumps}` : null].filter(Boolean).join(", ")}),
    ...steps.map((s) => el("div", {className: "step"}, el("span", {className: "muted", textContent: `${s.t} s`}), el("div", {},
      s.text ? el("p", {textContent: s.text}) : el("code", {title: s.result || "", textContent: `${s.tool}(${Object.entries(s.args).map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(", ")})`}),
      s.ok === false ? el("p", {className: "error", textContent: s.result}) : null,
      s.frame ? el("img", {loading: "lazy", alt: "what the AI saw", src: `/api/runs/${id}/frame?${at}&name=${encodeURIComponent(s.frame)}`}) : null))));
  $("story").hidden = false;
  $("story").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
}

// pictures are asked for one by one, each after the last has arrived, so they never pile up
function renderLive(place, live) {
  for (const other of document.querySelectorAll(".live")) if (other !== place) other.replaceChildren();
  while (place.children.length > live.length) place.lastChild.remove();
  while (place.children.length < live.length) {
    const number = place.children.length, box = el("div", {className: "worker"}, el("p"));
    for (const [camera, alt] of [["arm", "the whole simulated arm"], ["wrist", "the wrist camera, which is what the AI sees"]]) {
      const img = el("img", {alt}), next = () => { if (img.isConnected) img.src = `/api/live/${number}/${camera}?${Date.now()}`; };
      img.onload = () => setTimeout(next, 120);
      img.onerror = () => setTimeout(next, 1000);
      box.append(img);
      setTimeout(next);
    }
    place.append(box);
  }
  live.forEach((now, i) => {
    const text = now.task === "practice" ? `${oneName(now.model)} is practising. Left: the whole arm. Right: what the AI sees.` : now.bench ? "Left: the whole arm. Right: the wrist camera, all that the test can see." : now.model ? `${place.id === "s-live" ? `${now.task}: ` : ""}${oneName(now.model)}, trial ${now.trial + 1}. Left: the whole arm. Right: what the AI sees.` : "Getting ready…";
    const p = place.children[i].firstChild;
    if (p.textContent !== text) p.textContent = text;
  });
}

// ---- tests that run by themselves, and what keeps failing ----

const benchName = (b) => (b.kind === "board" ? "Sophia Lake" : "Block practice") + (b.fault ? ` (${b.fault.replace("_", " ")})` : "");

$("new-bench").addEventListener("click", () => {
  shown = null;
  if (!$("b-fault").options.length) $("b-fault").replaceChildren(new Option("none: a healthy board", ""), ...Object.entries(library.faults).map(([k, v]) => new Option(v, k)));
  $("b-rounds").max = library.max_rounds;
  $("b-error").textContent = "";
  show("bench-form");
  renderLists();
  scrollTo(0, 0);
});
$("b-kind").addEventListener("change", () => {
  const blocks = $("b-kind").value === "blocks";
  $("b-fault-field").hidden = blocks;
  $("b-rounds-field").hidden = !blocks;
});
$("b-run").addEventListener("click", async () => {
  const kind = $("b-kind").value;
  $("b-run").disabled = true;
  $("b-error").textContent = "";
  try {
    const {id} = await act("run-bench", {kind, seed: +$("b-seed").value, ...(kind === "board" ? {fault: $("b-fault").value} : {rounds: +$("b-rounds").value})});
    await loadLibrary();
    await showBench(id);
  } catch (e) { $("b-error").textContent = e.message; }
  updateRunButton();
});

async function showBench(id, again) {
  const next = await call(`bench/${id}`);
  if (again && ($("bench-result").hidden || benchRun.id !== id)) return;
  shown = null;
  const news = !again || JSON.stringify(next) !== JSON.stringify(benchRun);
  benchRun = next;
  show("bench-result");
  const lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.bench === id;
  renderLive($("b-live"), active ? lab.live : []);
  if (!again) { renderLists(); scrollTo(0, 0); }
  if (!news && $("b-actions").dataset.active === String(active)) return;
  $("b-actions").dataset.active = active;
  const b = next, good = b.steps.filter((s) => s.result === "worked").length, unfinished = b.status === "running" && !active && state && lab.state === "idle";
  $("b-name").textContent = benchName(b);
  $("b-about").textContent = `Started ${b.started}, seed ${b.seed}${b.seconds ? `, took ${Math.round(b.seconds)} s` : ""}. ${good} of ${b.steps.length} steps worked.`;
  $("b-status").className = `verdict ${b.status === "passed" ? "good" : b.status === "running" && !unfinished ? "" : "error"}`;
  $("b-status").textContent = unfinished ? "Broke off" : b.status[0].toUpperCase() + b.status.slice(1);
  $("b-findings").replaceChildren(...b.findings.map((f) => el("li", {textContent: f})));
  $("b-actions").replaceChildren(...(active ? [] : [
    el("button", {textContent: "Export", onclick: () => download(`${benchName(b)} test`, b)}),
    el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this test and its pictures?")) return;
      try { await act("delete-bench", {id}); } catch (e) { return alert(e.message); }
      benchRun = null;
      show("empty");
      await loadLibrary();
    }})]));
  $("b-steps").replaceChildren(el("thead", {}, el("tr", {}, ...["Step", "The check says", "Why", "What really happened", ""].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...b.steps.map((s, i) => el("tr", {}, el("th", {scope: "row", textContent: s.button ? s.button.toUpperCase().replace("_", " ") : `Round ${s.round}: ${s.action === "pick" ? "pick up" : "put down"}`}),
      el("td", {className: s.result === "worked" ? "good" : s.result === "failed" ? "error" : "", textContent: `${{worked: "✓", failed: "✕"}[s.result] || "?"} ${s.result}`}),
      el("td", {textContent: s.why}), el("td", {className: "muted", textContent: s.really}),
      el("td", {}, s.picture ? el("a", {href: `/api/bench/${id}/${i}`, target: "_blank", textContent: "picture"}) : null)))));
}

$("show-failures").addEventListener("click", async () => {
  const {failures} = await call("failures");
  shown = null;
  $("f-table").replaceChildren(el("thead", {}, el("tr", {}, ...["Task", "What went wrong", "How often", "Latest run", "What to do"].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...failures.map((f) => el("tr", {}, el("th", {scope: "row", textContent: f.task}), el("td", {textContent: f.kind}),
      el("td", {textContent: `${f.times} of ${f.attempts}`}), el("td", {textContent: f.latest}),
      el("td", {}, f.advice, f.retest ? el("small", {textContent: "The skills have changed since: try it again."}) : null)))));
  if (!failures.length) $("f-table").append(el("caption", {textContent: "Nothing has failed yet."}));
  show("failures");
  renderLists();
  scrollTo(0, 0);
});

// ---- can it learn by itself? ----

$("new-learning").addEventListener("click", () => {
  shown = null;
  if (!$("l-task").options.length) $("l-task").replaceChildren(...Object.entries(library.learn_tasks || {}).map(([k, t]) => new Option(t.name, k)));
  const known = state && state.models || [], checked = [...$("l-models").querySelectorAll("input:checked")].map((i) => i.value);
  $("l-models").replaceChildren(...known.map((m) => el("label", {className: "model"}, el("input", {type: "checkbox", value: m.model, disabled: !m.ready, checked: checked.includes(m.model)}),
    el("span", {}, names(m.model).join(" · "), el("small", {textContent: m.detail})))));
  $("l-error").textContent = known.length ? "" : "Still checking which AIs are signed in. Press New again in a moment.";
  show("learning-form");
  renderLists();
  scrollTo(0, 0);
});
$("l-run").addEventListener("click", async () => {
  $("l-run").disabled = true;
  $("l-error").textContent = "";
  try {
    const models = [...$("l-models").querySelectorAll("input:checked")].map((i) => i.value);
    const {id} = await act("run-learning", {learning: {task: $("l-task").value, models, tries: +$("l-tries").value, seed: +$("l-seed").value,
      learn_usd: +$("l-learn").value, learn_minutes: +$("l-minutes").value, max_trial_usd: +$("l-trial").value,
      max_model_usd: +$("l-cost").value, max_cost_usd: +$("l-cost").value * Math.max(1, models.length), at_once: Math.max(1, Math.min(3, models.length))}});
    await loadLibrary();
    await showLearning(id);
  } catch (e) { $("l-error").textContent = e.message; }
  updateRunButton();
});

async function showLearning(id, again) {
  const next = await call(`learning/${id}`);
  if (again && ($("learning-result").hidden || learning.id !== id)) return;
  shown = null;
  const lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.learning === id;
  const news = !again || JSON.stringify(next) !== JSON.stringify(learning) || $("lr-actions").dataset.active !== String(active);
  learning = next;
  show("learning-result");
  renderLive($("lr-live"), active ? lab.live : []);
  if (!again) { renderLists(); scrollTo(0, 0); }
  if (!news) return;
  $("lr-actions").dataset.active = active;
  const r = next, spec = r.spec;
  $("lr-name").textContent = spec.name;
  $("lr-about").textContent = `${taskName(spec.scene, spec.target)}, ${variation(spec.vary)}. Started ${r.started}. So far ${money(r.cost_usd)} of at most ${money(spec.max_cost_usd)}${spec.max_model_usd ? `, ${money(spec.max_model_usd)} per model` : ""}.`;
  $("lr-note").textContent = active ? "" : r.finished ? "Finished." : `Not finished. ${r.note}`;
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: spec.max_cost_usd, ariaLabel: "Limit for everything in US$", style: "width: 90px"});
  $("lr-actions").replaceChildren(...(active ? [] : [
    ...(r.finished ? [] : [el("button", {className: "primary", textContent: "Continue", onclick: async () => {
      try { await act("resume-learning", {id, max_cost_usd: +limit.value}); } catch (e) { alert(e.message); }
    }}), el("label", {className: "row"}, "with a limit of $", limit)]),
    el("button", {textContent: "Export", onclick: () => download(`${spec.name} learning`, r)}),
    el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this learning run, its pictures and the skills it wrote?")) return;
      try { await act("delete-learning", {id}); } catch (e) { return alert(e.message); }
      learning = null;
      show("empty");
      await loadLibrary();
    }})]));
  const tries = (line, run) => !line || !line.trials ? "–" : el("button", {className: "link", textContent: `${line.ok} of ${line.trials}`, title: "See every try", onclick: () => showRun(run)});
  const each = (line) => line && line.trials && line.cost_usd != null ? money(line.cost_usd / line.trials) : "–";
  const falsely = (n, of) => of && !Number.isNaN(n) ? `${n} of ${of}` : "–";
  $("lr-table").replaceChildren(el("thead", {}, el("tr", {}, ...["Model", "First tries", "Practice", "Tries again", "Cost per try, before", "after", "AI said done, but wasn't", "Its program alone, no AI"].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...r.models.map((m) => {
      const p = m.practice, layouts = p && p.layouts ? p.layouts.length : 0;
      return el("tr", {}, el("th", {scope: "row", textContent: oneName(m.model)}), el("td", {}, tries(m.first, r.first)),
        el("td", {}, !p ? "–" : p.outcome === "not needed" ? "not needed" : el("button", {className: "link", textContent: p.error ? "broke off" : p.outcome, title: p.error || "See the whole session", onclick: () => showRun(r.practice)}),
          layouts ? el("small", {textContent: ` ${money(p.cost_usd)}, ${Math.round(p.wall_s / 60)} min, ${layouts} layouts, done on ${p.layouts.filter((l) => l.ok).length}`}) : null),
        el("td", {}, tries(m.again, m.again_run)), el("td", {textContent: each(m.first)}), el("td", {textContent: each(m.again)}),
        el("td", {textContent: falsely(m.first.false_successes + (m.again ? m.again.false_successes : 0), m.first.trials + (m.again ? m.again.trials : 0))}),
        el("td", {}, m.alone ? `${m.alone.ok} of ${m.alone.trials}` : "–", m.alone ? el("small", {textContent: ` said done, but wasn't: ${m.alone.false_successes}`}) : null));
    })));
  $("lr-skills").replaceChildren(...r.models.flatMap((m) => m.skills.map((s) => el("details", {}, el("summary", {textContent: `${oneName(m.model)}: ${s.name}${s.program ? " (with a program)" : ""}`}),
    el("pre", {textContent: s.note || ""}), s.program ? el("pre", {textContent: s.program}) : null))));
  if (!$("lr-skills").children.length) $("lr-skills").append(el("p", {className: "muted", textContent: "Nothing yet."}));
}

// ---- repeated practice ----

const SEES = {plain: "Only the end result", record: "Every step"};
$("new-repeats").addEventListener("click", () => {
  shown = null;
  if (!$("r-task").options.length) $("r-task").replaceChildren(...Object.entries(library.learn_tasks || {}).map(([k, t]) => new Option(t.name, k)));
  const known = state && state.models || [], before = $("r-model").value, ready = known.find((m) => m.ready);
  $("r-model").replaceChildren(...known.map((m) => Object.assign(new Option(names(m.model).join(" · "), m.model), {disabled: !m.ready})));
  if (before || ready) $("r-model").value = before || ready.model;
  $("r-error").textContent = known.length ? "" : "Still checking which AIs are signed in. Press New again in a moment.";
  show("repeats-form");
  renderLists();
  scrollTo(0, 0);
});
$("r-run").addEventListener("click", async () => {
  $("r-run").disabled = true;
  $("r-error").textContent = "";
  try {
    const versions = $("r-versions").value.split(",");
    const {id} = await act("run-repeats", {repeats: {task: $("r-task").value, model: $("r-model").value, versions, repeats: +$("r-repeats").value,
      checks: +$("r-checks").value, seed: +$("r-seed").value, learn_usd: +$("r-learn").value, learn_minutes: +$("r-minutes").value,
      max_cost_usd: +$("r-cost").value, at_once: 2}});
    await loadLibrary();
    await showRepeats(id);
  } catch (e) { $("r-error").textContent = e.message; }
  $("r-run").disabled = false;
});

async function showRepeats(id, again) {
  const next = await call(`repeats/${id}`);
  if (again && ($("repeats-result").hidden || repeated.id !== id)) return;
  shown = null;
  const lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.repeats === id;
  const news = !again || JSON.stringify(next) !== JSON.stringify(repeated) || $("rr-actions").dataset.active !== String(active);
  repeated = next;
  show("repeats-result");
  renderLive($("rr-live"), active ? lab.live : []);
  if (!again) { renderLists(); scrollTo(0, 0); }
  if (!news) return;
  $("rr-actions").dataset.active = active;
  const r = next, spec = r.spec;
  $("rr-name").textContent = spec.name;
  $("rr-about").textContent = `${oneName(spec.model)}, ${spec.repeats} practices per version, ${spec.checks} new layouts for each program, ${variation(spec.vary)}. Started ${r.started}. So far ${money(r.cost_usd)} of at most ${money(spec.max_cost_usd)}.`;
  $("rr-note").textContent = (active ? "" : r.finished ? "Finished. " : `Not finished. ${r.note} `) + (r.broke_off.length ? `${r.broke_off.length} practice${r.broke_off.length > 1 ? "s" : ""} broke off and ${r.broke_off.length > 1 ? "don't" : "doesn't"} count.` : "");
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: spec.max_cost_usd, ariaLabel: "Limit for everything in US$", style: "width: 90px"});
  $("rr-actions").replaceChildren(...(active ? [] : [
    ...(r.finished ? [] : [el("button", {className: "primary", textContent: "Continue", onclick: async () => {
      try { await act("resume-repeats", {id, max_cost_usd: +limit.value}); } catch (e) { alert(e.message); }
    }}), el("label", {className: "row"}, "with a limit of $", limit)]),
    el("button", {textContent: "Export", onclick: () => download(`${spec.name} repeated practice`, r)}),
    el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this repeated practice, its pictures and the skills it wrote?")) return;
      try { await act("delete-repeats", {id}); } catch (e) { return alert(e.message); }
      repeated = null;
      show("empty");
      await loadLibrary();
    }})]));
  const table = (heads, rows) => [el("thead", {}, el("tr", {}, ...heads.map((t) => el("th", {scope: "col", textContent: t})))), el("tbody", {}, ...rows)];
  $("rr-table").replaceChildren(...table(["What it sees of a failed try", "Success of its programs, on average", "Worst and best practice", "Said done, but wasn't", "Cost per practice"], r.lines.map((v) => el("tr", {},
    el("th", {scope: "row", textContent: SEES[v.version]}), el("td", {}, v.done ? percent(v.mean) : "–", el("small", {textContent: ` ${v.done} of ${spec.repeats} practices`})),
    el("td", {textContent: v.done ? `${percent(v.low)} to ${percent(v.high)}` : "–"}), el("td", {textContent: v.tests ? `${v.false_successes} of ${v.tests}` : "–"}),
    el("td", {textContent: money(v.cost_usd)})))));
  const each = r.lines.flatMap((v) => v.sessions);
  $("rr-sessions").replaceChildren(...table(["Practice", "What it wrote", "Its program alone, no AI", "Said done, but wasn't"], each.map((s) => {
    const p = s.practice;
    return el("tr", {}, el("th", {scope: "row", textContent: `${SEES[s.version]}, ${s.repeat + 1}`}),
      el("td", {}, !p ? "–" : el("button", {className: "link", textContent: p.outcome, title: "See the practices", onclick: () => showRun(r.practice)}),
        p ? el("small", {textContent: ` ${money(p.cost_usd)}, ${Math.round(p.wall_s / 60)} min, ${p.layouts.length} layouts${p.reason === "budget" ? ", ended at its cost limit" : ""}`}) : null),
      el("td", {textContent: !p ? "–" : s.program ? `${s.ok} of ${s.tests}` : "no program: counts as 0"}), el("td", {textContent: s.tests ? `${s.false_successes} of ${s.tests}` : "–"}));
  })));
  $("rr-skills").replaceChildren(...each.flatMap((s) => (s.skills || []).map((k) => el("details", {}, el("summary", {textContent: `${SEES[s.version]}, ${s.repeat + 1}: ${k.name}${k.code ? " (with a program)" : ""}`}),
    el("pre", {textContent: k.note || ""}), k.code ? el("pre", {textContent: k.code}) : null))));
  if (!$("rr-skills").children.length) $("rr-skills").append(el("p", {className: "muted", textContent: "Nothing yet."}));
}

// ---- jobs: tries, and learns by itself what it can't do ----

$("new-job").addEventListener("click", () => {
  shown = null;
  const known = state && state.models || [], learned = library.learned || [];
  if (!steps.length) addStep();
  const choices = () => known.map((m) => Object.assign(new Option(names(m.model).join(" · "), m.model), {disabled: !m.ready}));
  const before = $("j-model").value, teacher = $("j-teacher").value;
  $("j-model").replaceChildren(...choices());
  $("j-teacher").replaceChildren(new Option("the same AI", ""), ...choices());
  $("j-teacher").value = teacher;
  if (before) $("j-model").value = before;
  else { const ready = known.find((m) => m.ready); if (ready) $("j-model").value = ready.model; }
  $("j-learned").textContent = learned.length ? `So far: ${learned.map((s) => s.name).join(", ")}` : "It hasn't learned any yet.";
  $("j-library").replaceChildren(...(learned.length ? [el("h3", {textContent: "What it has learned"}),
    el("p", {className: "muted", textContent: "For the simulator only. A real arm uses only skills that a person approved."}),
    ...learned.map((s) => el("details", {}, el("summary", {textContent: `${s.name}: ${s.description}`}), el("pre", {textContent: s.note}),
      el("button", {type: "button", textContent: "Take it out", onclick: async () => {
        if (!confirm(`Take ${s.name} out of the learned skills? A copy is kept.`)) return;
        try { await act("forget-skill", {name: s.name}); } catch (e) { return alert(e.message); }
        await loadLibrary();
        $("new-job").click();
      }})))] : []));
  $("j-error").textContent = known.length ? "" : "Still checking which AIs are signed in. Press New again in a moment.";
  show("job-form");
  renderLists();
  scrollTo(0, 0);
});
const MOST_STEPS = 10;
let steps = [];                                         // the form's steps: {task, prompt}
function addStep() {
  const all = library.job_tasks, usual = Object.keys(all).filter((k) => !steps.length || all[k].scene === all[steps[0].task].scene);
  const last = steps.length && steps[steps.length - 1].task, task = usual.find((k) => steps.length && k !== last) || usual[0];
  steps.push({task, prompt: all[task].prompt});
  showSteps();
}
function showSteps() {
  const all = library.job_tasks;
  $("j-steps").replaceChildren(...steps.map((step, i) => {
    const choices = Object.entries(all).filter(([, t]) => !i || t.scene === all[steps[0].task].scene);      // the same things stay on the table
    const pick = el("select", {}, ...choices.map(([k, t]) => new Option(taskName(t.scene, t.target), k))), text = el("textarea", {rows: 3, maxLength: 2000, value: step.prompt});
    pick.value = step.task;
    pick.addEventListener("change", () => {
      steps[i] = {task: pick.value, prompt: all[pick.value].prompt};
      if (!i) steps = steps.filter((s) => all[s.task].scene === all[pick.value].scene);
      showSteps();
    });
    text.addEventListener("input", () => { step.prompt = text.value; });
    return el("div", {}, el("label", {className: "field"}, steps.length > 1 ? `Step ${i + 1}` : "Job", pick), el("label", {className: "field"}, "Instruction", text),
      i ? el("button", {type: "button", textContent: `Remove step ${i + 1}`, onclick: () => { steps.splice(i, 1); showSteps(); }}) : null);
  }));
  $("j-add").disabled = steps.length >= MOST_STEPS;
  const fault = $("j-fault").value, faults = all[steps[0].task].faults;
  $("j-fault").replaceChildren(new Option("nothing", ""), ...Object.entries(faults).map(([k, words]) => new Option(words, k)));
  $("j-fault").value = fault in faults ? fault : "";
}
$("j-add").addEventListener("click", addStep);
$("j-run").addEventListener("click", async () => {
  $("j-run").disabled = true;
  $("j-error").textContent = "";
  try {
    const {id} = await act("run-job", {job: {steps, model: $("j-model").value, teacher: $("j-teacher").value, start_empty: $("j-empty").checked,
      max_cost_usd: +$("j-cost").value, attempts: +$("j-attempts").value, rounds: +$("j-rounds").value, max_trial_usd: +$("j-trial").value,
      learn_usd: +$("j-learn").value, learn_minutes: +$("j-minutes").value, seed: +$("j-seed").value, fault: $("j-fault").value}});
    await loadLibrary();
    await showJob(id);
  } catch (e) { $("j-error").textContent = e.message; }
  $("j-run").disabled = false;
});

async function showJob(id, again) {
  const next = await call(`job/${id}`);
  if (again && ($("job-result").hidden || job.id !== id)) return;
  shown = null;
  const lab = state ? state.lab : {state: "idle"}, active = lab.state !== "idle" && lab.job === id;
  const news = !again || JSON.stringify(next) !== JSON.stringify(job) || $("jr-actions").dataset.active !== String(active);
  job = next;
  show("job-result");
  renderLive($("jr-live"), active ? lab.live : []);
  if (!again) { renderLists(); scrollTo(0, 0); }
  if (!news) return;
  $("jr-actions").dataset.active = active;
  const j = next, spec = j.spec, last = j.rounds[j.rounds.length - 1], status = j.status === "running" && !active ? "paused" : j.status;
  const plan = spec.steps || [spec], many = plan.length > 1, at = (j.past || []).length;
  $("jr-name").textContent = many ? spec.name : spec.prompt;
  $("jr-steps").replaceChildren(...(many ? plan.map((s, i) => el("li", {}, el("strong", {textContent: `${s.name}: ${i < at || status === "done" ? "done" : i > at ? "not started" :
    status === "running" ? "working on it" : status}`}), el("br"), s.prompt)) : []));
  const other = spec.teacher && spec.teacher !== spec.model ? `, and ${names(spec.teacher).join(" · ")} practises` : "";
  $("jr-about").textContent = `${names(spec.model).join(" · ")}${other ? " does the job" : ""}${other}. Started ${j.started}. So far ${money(j.cost_usd)} of at most ${money(spec.max_cost_usd)}. ` +
    `Skills at the start: ${j.started_with.join(", ") || "none"}.${spec.fault ? ` Broken on purpose: ${library.job_tasks[spec.task].faults[spec.fault]}.` : ""}`;
  $("jr-status").className = `verdict ${status === "done" ? "good" : status === "needs a person" ? "error" : ""}`;
  $("jr-status").textContent = {running: "Working on it", paused: "Paused", done: "Done", "needs a person": "Needs a person"}[status];
  $("jr-note").textContent = !active ? j.note : (many ? `Step ${at + 1} of ${plan.length}. ` : "") + (last && last.accepted == null ? (last.program ? `Testing its skill without AI: ${last.rows.length} of ${spec.checks} layouts.` : "Practising.") : "Trying the task.");
  const limit = el("input", {type: "number", min: 0.01, max: 1000, step: "any", value: spec.max_cost_usd, ariaLabel: "Limit for everything in US$", style: "width: 90px"});
  const goOn = async (more) => { try { await act("resume-job", {id, max_cost_usd: +limit.value, ...more}); } catch (e) { alert(e.message); } };
  $("jr-actions").replaceChildren(...(active ? [] : [
    ...(status === "paused" ? [el("button", {className: "primary", textContent: "Continue", onclick: () => goOn()}), el("label", {className: "row"}, "with a limit of $", limit)] : []),
    ...(status === "needs a person" && j.repairable ? [el("button", {className: "primary", textContent: "I put it right, go on", onclick: () => goOn({repaired: true})})] : []),
    el("button", {textContent: "Export", onclick: () => download(`${spec.name} job`, j)}),
    el("button", {textContent: "Delete", onclick: async () => {
      if (!confirm("Delete this job and its pictures? What it learned stays.")) return;
      try { await act("delete-job", {id}); } catch (e) { return alert(e.message); }
      job = null;
      show("empty");
      await loadLibrary();
    }})]));
  const kinds = {attempt: "Tried", decide: "Decided", practice: "Practised", test: "Tested the skill", step: "Next step", done: "Done", "needs a person": "Asks for a person"};
  $("jr-log").replaceChildren(el("thead", {}, el("tr", {}, ...["Step", "What happened", "Cost", "What really happened (it can't see this)"].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...j.log.map((e) => {
      const target = e.run || (e.kind === "attempt" ? j.attempts : e.kind === "practice" ? j.rounds[e.round].practice : null);
      return el("tr", {}, el("th", {scope: "row"}, target ? el("button", {className: "link", textContent: kinds[e.kind], title: "See every step", onclick: () => showRun(target)}) : kinds[e.kind] || e.kind,
        el("small", {textContent: many && e.step != null ? `${e.at}, step ${e.step + 1}` : e.at})),
        el("td", {textContent: e.text}), el("td", {textContent: e.cost_usd == null ? "–" : money(e.cost_usd)}),
        el("td", {textContent: e.truth ? (e.truth === "ok" ? "the task was done" : e.truth) : "–"}));
    })));
  if (!j.log.length) $("jr-log").append(el("caption", {textContent: "Nothing yet."}));
  $("jr-skills").replaceChildren(...j.skills.map((s) => el("details", {}, el("summary", {textContent: `${s.name} (${s.accepted ? "accepted" : "not accepted"})`}),
    el("pre", {textContent: s.note || ""}), s.program ? el("pre", {textContent: s.program}) : null)));
  if (!j.skills.length) $("jr-skills").append(el("p", {className: "muted", textContent: "None so far."}));
}

loadLibrary().then(poll);

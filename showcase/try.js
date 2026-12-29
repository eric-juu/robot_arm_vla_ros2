// "Try it yourself": draws the world, runs experiments as fast as the browser can, and replays single trials live.
import {get, openWorld} from "./player.js";
import {checkSpec, likelyRange, prepare, runTick, runTrial, sample, stepToward} from "./sim.js";
import {View} from "./draw.js";

const $ = (id) => document.getElementById(id);
const JOINTS = ["shoulder pan", "shoulder lift", "elbow", "wrist roll", "wrist flex", "gripper roll", "gripper"];
const abouts = {}, worlds = {};
let view, world, live = null, wanted = null, gripper = 1, running = false, cancelled = false, extra = {};

function say(text, error) { $("status").textContent = text; $("status").className = error ? "error" : ""; }

async function openScene(name) {
  if (!worlds[name]) {
    $("loading").hidden = false;
    worlds[name] = await openWorld(name);
    $("loading").hidden = true;
  }
  world = worlds[name];
  $("scene").value = name;
  const names = world.about.targets.map((t) => new Option(t.toUpperCase().replace("_", " "), t));
  $("target").replaceChildren(...names);
  if (world.about.targets.includes("rst")) $("target").value = "rst";       // the easiest one to reach
  $("target-field").hidden = names.length < 2;
  view.load(world);
  resetScene();
}

function resetScene() {
  live = null;
  world.change({});
  world.place(world.about.overview, 1);
  wanted = [...world.about.overview];
  gripper = 1;
  showJoints();
}

// ---- the form and experiment files ----

function readForm() {
  const vary = {...extra};
  for (const [id, factor] of [["position_mm", 1], ["angle_deg", 1], ["motors", 0.01]]) {
    const value = +($(id).value * factor).toFixed(6);
    if (value) vary[id] = value; else delete vary[id];
  }
  return checkSpec({version: 1, name: `${$("target").value}, ${$("who").value}`, scene: $("scene").value, target: $("target").value,
    who: $("who").value, trials: +$("trials").value, seed: 1, ...readForm.kept, vary}, abouts);
}
readForm.kept = {};         // name and seed of an imported file

$("export").addEventListener("click", () => {
  try {
    const {who, ...spec} = readForm(), url = URL.createObjectURL(new Blob([JSON.stringify(spec, null, 1)], {type: "application/json"}));
    Object.assign(document.createElement("a"), {href: url, download: `${spec.name.replace(/[^\w-]+/g, "-")}.json`}).click();
    URL.revokeObjectURL(url);
  } catch (e) { say(e.message, true); }
});
$("import").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", async () => {
  try {
    const data = JSON.parse(await $("file").files[0].text()), spec = checkSpec(data.experiment || data, abouts);
    if (running) throw new Error("stop the running experiment first");
    await openScene(spec.scene);
    $("target").value = spec.target; $("who").value = spec.who; $("trials").value = spec.trials;
    $("position_mm").value = spec.vary.position_mm || 0; $("angle_deg").value = spec.vary.angle_deg || 0; $("motors").value = +((spec.vary.motors || 0) * 100).toFixed(3);
    extra = {...spec.vary};                 // settings this page has no field for are kept
    readForm.kept = {name: spec.name, seed: spec.seed};
    say(`Loaded “${spec.name}”.`);
  } catch (e) { say(`That file can't be used: ${e.message}`, true); }
  $("file").value = "";
});

// ---- running ----

function busy(on) {
  running = on;
  for (const id of ["run", "watch", "scene", "import", "reset"]) $(id).disabled = on;
  for (const b of document.querySelectorAll("[data-preset]")) b.disabled = on;
  $("stop").hidden = !on;
}
$("stop").addEventListener("click", () => { cancelled = true; });

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  let spec;
  try { spec = readForm(); } catch (err) { return say(err.message, true); }
  busy(true);
  cancelled = false;
  const rows = [];
  try {
    for (let i = 0; i < spec.trials && !cancelled; i++) {
      rows.push(runTrial(world, spec, i));
      say(`${rows.length} of ${spec.trials} trials done, ${rows.filter((r) => r.ok).length} worked`);
      await new Promise((next) => setTimeout(next));      // let the page draw
    }
    if (cancelled) say("Stopped early."); else say("");
    showResult(spec, rows);
  } catch (err) { say(`The simulator failed: ${err.message}`, true); }
  busy(false);
  resetScene();
});

for (const b of document.querySelectorAll("[data-preset]")) b.addEventListener("click", async () => {
  const [moved, turned, who] = b.dataset.preset.split(",");
  extra = {}; readForm.kept = {};
  try { if ($("scene").value !== "sophia" || !world) await openScene("sophia"); } catch (e) { return failed(e); }
  $("target").value = "rst"; $("position_mm").value = moved; $("angle_deg").value = turned; $("who").value = who; $("motors").value = 0; $("trials").value = 20;
  $("form").requestSubmit();
});

let watched = 0;
$("watch").addEventListener("click", () => {
  try { watch(readForm(), watched++); } catch (e) { say(e.message, true); }
});

function watch(spec, trial) {
  if (running) return;
  const script = prepare(world, spec, sample(spec, trial));
  if (!script) return say(`Trial ${trial + 1}: the board is out of the arm's reach.`, true);
  busy(true);
  cancelled = false;
  live = {script, spec, trial};
  say(`Trial ${trial + 1}, in real time…`);
  $("view").scrollIntoView({block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
}

const TICK = 0.05;
let clock = 0, near = true;
new IntersectionObserver((entries) => { near = entries.at(-1).isIntersecting || !!live; }).observe($("view"));
function frame(now) {
  requestAnimationFrame(frame);
  if (!world || !near || (running && !live)) return;             // an experiment is using the world
  now /= 1000;
  clock = Math.max(clock, now - 0.15);                  // after a pause, don't race to catch up
  while (clock < now) {
    if (live) {
      runTick(world, live.script);
      if (live.script.done || cancelled) {
        const {outcome} = world.judge(live.spec);
        say(cancelled ? "Stopped." : `Trial ${live.trial + 1}: ${outcome === "ok" ? "it worked" : outcome}.`);
        wanted = [...world.target]; gripper = world.gripper; live = null;
        showJoints();
        busy(false);
      }
    } else {
      world.target = stepToward(world.target, wanted, world.about.speed * TICK);
      world.gripper = gripper;
      for (let i = 0; i < world.about.command_steps; i++) world.step();
    }
    clock += TICK;
  }
  view.draw(world);
  const b = world.board, pressed = b && Object.entries(b.presses).filter(([, n]) => n).map(([k]) => k.toUpperCase().replace("_", " "));
  const text = b ? `Pressed: ${pressed.join(", ") || "nothing yet"}. Lights on: ${[...b.lit].sort().join(", ").replaceAll("_", " ") || "none"}.` : "";
  if ($("board").textContent !== text) $("board").textContent = text;
}

// ---- results ----

function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  if (text) node.textContent = text;
  return node;
}
function paragraph(text, className) { return Object.assign(document.createElement("p"), {textContent: text, className: className || ""}); }

function showResult(spec, rows) {
  if (!rows.length) return;
  const ok = rows.filter((r) => r.ok).length, [low, high] = likelyRange(ok, rows.length).map((v) => Math.round(v * 100)), failures = {};
  for (const r of rows) if (!r.ok) failures[r.outcome] = (failures[r.outcome] || 0) + 1;
  const parts = [paragraph(`${ok} of ${rows.length} worked`, "score"), paragraph(`The true success rate is likely between ${low}% and ${high}%.`)];
  if (ok < rows.length) parts.push(paragraph(`Failures: ${Object.entries(failures).map(([k, n]) => `${k} (${n})`).join(", ")}.`));
  const limit = spec.vary.position_mm;
  if (limit) {
    const box = svg("svg", {viewBox: "0 0 300 300", class: "plot", role: "img", "aria-label": "where each trial was moved to, and whether it worked"}), scale = 126 / limit;
    box.append(svg("line", {x1: 10, x2: 290, y1: 150, y2: 150}), svg("line", {x1: 150, x2: 150, y1: 10, y2: 290}),
      svg("text", {x: 290, y: 164, "text-anchor": "end"}, `${limit} mm right`), svg("text", {x: 155, y: 14}, `${limit} mm away`));
    for (const r of rows) {
      const x = 150 - r.change.y * 1000 * scale, y = 150 - r.change.x * 1000 * scale, mark = svg("g", {});
      mark.append(svg("title", {}, `Trial ${r.trial + 1}: ${r.ok ? "worked" : r.outcome}. Click to watch.`),
        svg("circle", {cx: x, cy: y, r: 8, fill: "transparent"}), r.ok ? svg("circle", {cx: x, cy: y, r: 4, class: "ok"}) :
          svg("path", {d: `M${x - 4} ${y - 4}l8 8m0 -8l-8 8`, class: "miss"}));
      mark.addEventListener("click", async () => {
        if (running) return;
        if ($("scene").value !== spec.scene) await openScene(spec.scene);
        watch(spec, r.trial);
      });
      box.append(mark);
    }
    parts.push(box, paragraph("Where it was moved to. Dot: worked. Cross: failed. Click one to watch it.", "muted"));
  }
  $("result").replaceChildren(...parts);
  $("result").hidden = false;
}

// ---- moving the arm by hand ----

const sliders = JOINTS.map((name, i) => {
  const label = document.createElement("label"), input = Object.assign(document.createElement("input"), {type: "range", step: 0.005}), out = document.createElement("output");
  label.append(name, input, out);
  input.addEventListener("input", () => {
    if (running) return showJoints();
    if (i === 6) gripper = +input.value; else wanted[i] = +input.value;
    out.textContent = (+input.value).toFixed(2);
  });
  $("joints").append(label);
  return [input, out];
});
function showJoints() {
  sliders.forEach(([input, out], i) => {
    input.min = i === 6 ? 0 : world.about.limits[0][i];
    input.max = i === 6 ? 1 : world.about.limits[1][i];
    input.disabled = i === 6 && world.about.holds_stylus;
    input.value = i === 6 ? gripper : wanted[i];
    out.textContent = (+input.value).toFixed(2);
  });
}
$("reset").addEventListener("click", resetScene);
$("scene").addEventListener("change", () => { extra = {}; readForm.kept = {}; $("result").hidden = true; openScene($("scene").value).catch(failed); });

function failed(error) { $("loading").hidden = false; $("loading").textContent = `The simulator could not start: ${error.message}`; console.error(error); }

try {
  view = new View($("view"), {background: getComputedStyle(document.documentElement).getPropertyValue("--table").trim(), haze: [1, 1.5]});
  for (const name of ["sophia", "tabletop"]) abouts[name] = await (await get(`models/${name}.json`)).json();
  await openScene("sophia");
  requestAnimationFrame(frame);
} catch (error) { failed(error); }

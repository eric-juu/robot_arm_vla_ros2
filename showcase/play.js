// The simulator to play with: drag the board or the block, let the arm go for it, run experiments as fast as the browser
// can, and replay single trials live.
import {get, openWorld} from "./player.js";
import {checkSpec, likelyRange, prepare, runTick, runTrial, sample, stepToward} from "./sim.js";
import {View} from "./draw.js";

const $ = (id) => document.getElementById(id);
const FIRST = "sophia";                 // the scene the page opens with: "sophia" (the dev board) or "tabletop" (a block)
const WORDS = {
  sophia: {title: "Move the board. See if the arm still finds the button.", go: "Press reset", swap: "Use a block instead", thing: "board"},
  tabletop: {title: "Move the block. See if the arm still picks it up.", go: "Pick it up", swap: "Use the dev board instead", thing: "block"},
};
const JOINTS = ["shoulder pan", "shoulder lift", "elbow", "wrist roll", "wrist flex", "gripper roll", "gripper"];
const MOST = 0.04, TICK = 0.05;         // how far from its saved place a thing may go, m (the experiments' limit); and s between commands
const name = (target) => target.toUpperCase().replace("_", " ");
const abouts = {}, worlds = {};
let view, world, live = null, wanted = null, gripper = 1, running = false, cancelled = false, extra = {}, kept = {};
let place = {x: 0, y: 0, yaw: 0}, moved = false, held = null;

function say(text, error) { $("status").textContent = text; $("status").className = error ? "error" : ""; }
const tell = (text) => { if ($("says").textContent !== text) $("says").textContent = text; };
const who = () => document.querySelector("[name=who]:checked").value;

async function openScene(scene) {
  if (!worlds[scene]) tell("Loading the simulator (about 5 MB)…");
  world = worlds[scene] ??= await openWorld(scene);
  const words = WORDS[scene], {about} = world;
  $("title").textContent = words.title; $("go").textContent = words.go; $("swap").textContent = words.swap;
  $("target").replaceChildren(...about.targets.map((t) => new Option(name(t), t)));
  if (about.targets.includes("rst")) $("target").value = "rst";       // the easiest one to reach
  $("target-field").hidden = about.targets.length < 2;
  view.load(world);
  const [x, y] = about.subject.xyz, half = (about.subject.size || [])[0] / 2;
  view.mark(world.board ? [[0, 0], [about.size[0], 0], about.size, [0, about.size[1]]].map(([a, b]) => world.onBoard(about.subject, a, b, 0)) :
    [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [x + a * half, y + b * half]), 0.0016, getComputedStyle(document.documentElement).getPropertyValue("--ink").trim());
  putBack();
}

// ---- moving the thing on the table ----

function put(x, y, yaw) {
  const limit = (v, most) => Math.min(most, Math.max(-most, v));
  place = {x: limit(x, MOST), y: limit(y, MOST), yaw: limit(yaw, Math.PI / 4)};
  const joints = world.joints();
  world.change(place);
  world.place(joints, 1);
  wanted = [...world.about.overview];       // the arm goes back to where it starts
  gripper = 1;
  showPlace();
}
function showPlace() {
  const mm = Math.round(Math.hypot(place.x, place.y) * 1000), turned = Math.round(Math.abs(place.yaw) * 180 / Math.PI), away = mm > 0 || turned > 0;
  $("offset").textContent = away ? `Moved ${mm} mm${turned ? `, turned ${turned}°` : ""}` : "";
  $("back").disabled = running || !away;
  view.outline.visible = away;
}
function putBack() {
  live = null;
  world.change({});
  world.place(world.about.overview, 1);
  put(0, 0, 0);
  tell(`The arm has saved where the ${WORDS[world.about.scene].thing} is now. Move it and try again.`);
  showJoints();
}
function hasMoved() {
  moved = true;
  tell(who() === "taught" ? `The arm still goes to the outline.` : `The arm is told where it really is.`);
}

function drag(canvas) {
  // these listeners come before the ones that turn the view
  canvas.addEventListener("pointerdown", (e) => {
    const at = !running && world && view.touches(e);
    if (!at) return;
    held = {height: at.z, x: place.x - at.x, y: place.y - at.y};
    view.controls.enabled = false;
    canvas.setPointerCapture(e.pointerId);
    canvas.classList.add("holding");
  }, {capture: true});
  canvas.addEventListener("pointermove", (e) => {
    if (!held) { if (world && !e.buttons) canvas.classList.toggle("over", !running && !!view.touches(e)); return; }
    const at = view.at(e, held.height);
    if (at) { put(held.x + at.x, held.y + at.y, place.yaw); hasMoved(); }
  });
  const drop = () => { held = null; view.controls.enabled = true; canvas.classList.remove("holding"); };
  for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) canvas.addEventListener(end, drop);
  canvas.addEventListener("touchstart", (e) => { if (held) e.preventDefault(); }, {passive: false});      // drag it, don't scroll the page
}
function nudge(way) {
  if (running || !world) return;
  if (way === "turn" || way === "turn back") {
    const next = place.yaw + (way === "turn" ? 1 : -1) * Math.PI / 36;
    put(place.x, place.y, way === "turn" && next > Math.PI / 4 + 1e-6 ? -Math.PI / 4 : next);
  } else {
    const d = view.direction(way === "left" || way === "right" ? "across" : "away"), far = way === "left" || way === "down" ? -0.005 : 0.005;
    put(place.x + d.x * far, place.y + d.y * far, place.yaw);
  }
  hasMoved();
}
for (const b of document.querySelectorAll("[data-nudge]")) b.addEventListener("click", () => nudge(b.dataset.nudge));
$("view").addEventListener("keydown", (e) => {
  const way = {ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down", ",": "turn back", ".": "turn"}[e.key];
  if (way && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); nudge(way); }
});
$("back").addEventListener("click", putBack);
$("swap").addEventListener("click", () => {
  extra = {}; kept = {}; $("result").hidden = true;
  say("Pick an experiment. Its results appear here.");
  busy(true);
  openScene(world.about.scene === "sophia" ? "tabletop" : "sophia").catch(failed).finally(() => { busy(false); showPlace(); });
});
for (const r of document.querySelectorAll("[name=who]")) r.addEventListener("change", () => { if (world && !running) hasMoved(); });

// ---- one go, live ----

function start(spec, change, trial = null) {
  if (running) return;
  place = {x: change.x || 0, y: change.y || 0, yaw: change.yaw || 0};
  const script = prepare(world, spec, change);
  showPlace();
  if (!script) { put(place.x, place.y, place.yaw); return tell("It's out of the arm's reach there. Move it closer to the outline."); }
  live = {script, spec, trial};
  cancelled = false;
  busy(true);
  tell(trial === null ? (world.board ? "The arm goes down to press…" : "The arm goes down to grip…") : `Trial ${trial + 1}, in real time…`);
}
$("go").addEventListener("click", () => {
  if (live) { cancelled = true; return; }
  moved = true;
  start({scene: world.about.scene, target: world.board ? "rst" : world.about.targets[0], who: who()}, place);
});
function verdict({ok, outcome}, spec) {
  const {about} = world;
  if (ok) return world.board ? `Pressed ${name(spec.target)}.${spec.target === "rst" ? " Watch the lights: the chip restarts." : ""}` : "Got it. The block is off the table.";
  if (spec.who === "exact" || Math.hypot(place.x, place.y) < 0.0005) return world.board ? `Missed: ${outcome}.` : "Missed: the block is still on the table.";
  if (!world.board) return `Missed. The block is ${Math.round(Math.hypot(place.x, place.y) * 1000)} mm from where the arm closed.`;
  const [a, b] = [about.subject, world.moved].map((p) => world.onBoard(p, ...about.buttons[spec.target], 0));
  return `${outcome === "missed" ? "Missed" : outcome[0].toUpperCase() + outcome.slice(1) + " instead"}. ${name(spec.target)} is ${Math.round(Math.hypot(a[0] - b[0], a[1] - b[1]) * 1000)} mm from where the arm went.`;
}

// ---- the form and experiment files ----

function readForm() {
  const vary = {...extra};
  for (const [id, factor] of [["position_mm", 1], ["angle_deg", 1], ["motors", 0.01]]) {
    const value = +($(id).value * factor).toFixed(6);
    if (value) vary[id] = value; else delete vary[id];
  }
  return checkSpec({version: 1, name: `${$("target").value}, ${$("method").value}`, scene: world.about.scene, target: $("target").value,
    who: $("method").value, trials: +$("count").value, seed: 1, ...kept, vary}, abouts);
}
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
    if (spec.scene !== world.about.scene) await openScene(spec.scene);
    $("target").value = spec.target; $("method").value = spec.who; $("count").value = spec.trials;
    $("position_mm").value = spec.vary.position_mm || 0; $("angle_deg").value = spec.vary.angle_deg || 0; $("motors").value = +((spec.vary.motors || 0) * 100).toFixed(3);
    extra = {...spec.vary};                 // settings this page has no field for are kept
    kept = {name: spec.name, seed: spec.seed};
    say(`Loaded “${spec.name}”.`);
  } catch (e) { say(`That file can't be used: ${e.message}`, true); }
  $("file").value = "";
});

// ---- many trials ----

function busy(on) {
  running = on;
  for (const b of document.querySelectorAll("#run-trials, #swap, #import, #back, [data-preset], [data-nudge]")) b.disabled = on;
  $("go").disabled = on && !live;
  $("go").textContent = live ? "Stop" : WORDS[world.about.scene].go;
}
$("stop").addEventListener("click", () => { cancelled = true; });

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  let spec;
  if (running || !world) return;
  try { spec = readForm(); } catch (err) { return say(err.message, true); }
  busy(true);
  cancelled = false;
  $("stop").hidden = false;
  const rows = [], before = place;
  try {
    for (let i = 0; i < spec.trials && !cancelled; i++) {
      rows.push(runTrial(world, spec, i));
      say(`${rows.length} of ${spec.trials} trials done, ${rows.filter((r) => r.ok).length} worked`);
      await new Promise((next) => setTimeout(next));      // let the page draw
    }
    say(cancelled ? "Stopped early." : "");
    showResult(spec, rows);
  } catch (err) { say(`The simulator failed: ${err.message}`, true); }
  $("stop").hidden = true;
  busy(false);
  world.place(world.about.overview, 1);
  put(before.x, before.y, before.yaw);
});
for (const b of document.querySelectorAll("[data-preset]")) b.addEventListener("click", () => {
  const [far, turned, method] = b.dataset.preset.split(",");
  extra = {}; kept = {};
  if (world.board) $("target").value = "rst";
  $("position_mm").value = far; $("angle_deg").value = turned; $("method").value = method; $("motors").value = 0; $("count").value = 20;
  $("form").requestSubmit();
});

function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  if (text) node.textContent = text;
  return node;
}
const paragraph = (text, className = "") => Object.assign(document.createElement("p"), {textContent: text, className});

function showResult(spec, rows) {
  if (!rows.length) return;
  const ok = rows.filter((r) => r.ok).length, [low, high] = likelyRange(ok, rows.length).map((v) => Math.round(v * 100)), failures = {};
  for (const r of rows) if (!r.ok) failures[r.outcome] = (failures[r.outcome] || 0) + 1;
  const parts = [paragraph(`${ok} of ${rows.length} worked`, "score"), paragraph(`The true success rate is likely between ${low}% and ${high}%.`)];
  if (ok < rows.length) parts.push(paragraph(`Failures: ${Object.entries(failures).map(([k, n]) => `${k} (${n})`).join(", ")}.`));
  const limit = spec.vary.position_mm;
  if (limit) {
    const box = svg("svg", {viewBox: "0 0 300 300", class: "plot", role: "group", "aria-label": "Where each trial was moved to, and whether it worked"}), scale = 126 / limit;
    box.append(svg("line", {x1: 10, x2: 290, y1: 150, y2: 150}), svg("line", {x1: 150, x2: 150, y1: 10, y2: 290}),
      svg("text", {x: 290, y: 164, "text-anchor": "end"}, `${limit} mm right`), svg("text", {x: 155, y: 14}, `${limit} mm away`));
    for (const r of rows) {
      const x = 150 - r.change.y * 1000 * scale, y = 150 - r.change.x * 1000 * scale, label = `Trial ${r.trial + 1}: ${r.ok ? "worked" : r.outcome}. Watch it.`;
      const mark = svg("g", {tabindex: 0, role: "button", "aria-label": label});
      mark.append(svg("title", {}, label), svg("circle", {cx: x, cy: y, r: 9, fill: "transparent"}), r.ok ? svg("circle", {cx: x, cy: y, r: 4.5, class: "ok"}) :
        svg("path", {d: `M${x - 4} ${y - 4}l8 8m0 -8l-8 8`, class: "miss"}));
      const watch = () => {
        if (running || spec.scene !== world.about.scene) return;
        start(spec, sample(spec, r.trial), r.trial);
        $("play").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
      };
      mark.addEventListener("click", watch);
      mark.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); watch(); } });
      box.append(mark);
    }
    parts.push(box, paragraph("Where it was moved to, seen from the arm. Dot: worked. Cross: failed. Click one to watch it.", "small"));
  }
  $("result").replaceChildren(...parts);
  $("result").hidden = false;
}

// ---- moving the arm by hand ----

const sliders = JOINTS.map((joint, i) => {
  const label = document.createElement("label"), input = Object.assign(document.createElement("input"), {type: "range", step: 0.005}), out = document.createElement("output");
  label.append(joint, input, out);
  input.addEventListener("input", () => {
    if (running || !world) return showJoints();
    if (i === 6) gripper = +input.value; else wanted[i] = +input.value;
    out.textContent = (+input.value).toFixed(2);
  });
  $("joints").append(label);
  return [input, out];
});
function showJoints() {
  if (!world) return;
  sliders.forEach(([input, out], i) => {
    input.min = i === 6 ? 0 : world.about.limits[0][i];
    input.max = i === 6 ? 1 : world.about.limits[1][i];
    input.disabled = i === 6 && world.about.holds_stylus;
    input.value = i === 6 ? gripper : wanted[i];
    out.textContent = (+input.value).toFixed(2);
  });
}

// ---- drawing ----

let clock = 0, near = true;
function frame(now) {
  requestAnimationFrame(frame);
  if (!world || !(near || live) || (running && !live)) return;             // an experiment is using the world
  now /= 1000;
  clock = Math.max(clock, now - 0.15);                  // after a pause, don't race to catch up
  while (clock < now) {
    if (live) {
      runTick(world, live.script);
      if (live.script.done || cancelled) {
        const {spec, trial} = live, text = cancelled ? "Stopped." : verdict(world.judge(spec), spec);
        tell(trial === null ? text : `Trial ${trial + 1}. ${text}`);
        wanted = [...world.target]; gripper = world.gripper; live = null;
        busy(false);
        showPlace();
        showJoints();
      }
    } else {
      world.target = stepToward(world.target, wanted, world.about.speed * TICK);
      world.gripper = gripper;
      for (let i = 0; i < world.about.command_steps; i++) world.step();
    }
    clock += TICK;
  }
  view.draw(world);
  $("hint").hidden = moved;
  if (!moved) {
    const [x, y, z] = world.moved.xyz, at = view.onScreen([x, y, z + 0.03]);
    at[1] += $("view").offsetTop;
    $("hint").style.transform = `translate(${Math.round(at[0])}px, ${Math.round(at[1])}px)`;
  }
}

function failed(error) { tell(`The simulator could not start: ${error.message}. The rest of the page works without it.`); console.error(error); }

export async function startPlay() {
  try {
    const narrow = innerWidth < 900;
    view = new View($("view"), {background: getComputedStyle(document.documentElement).getPropertyValue("--table").trim(), haze: [0.9, 1.6], inset: narrow ? 0.3 : 0.17,
      from: narrow ? [0.8, -0.5, 0.46] : [0.8, -0.62, 0.42], at: narrow ? [0.15, 0, 0.13] : [0.1, -0.16, 0.13]});
    drag($("view"));
    new IntersectionObserver((entries) => { near = entries.at(-1).isIntersecting; }).observe($("view"));
    for (const scene of Object.keys(WORDS)) abouts[scene] = await (await get(`models/${scene}.json`)).json();
    await openScene(FIRST);
    $("hint").textContent = "Drag me";
    $("wrist").hidden = false;
    if (narrow) $("wrist").style.top = `${$("view").offsetTop + 14}px`;
    busy(false);
    showPlace();
    requestAnimationFrame(frame);
  } catch (error) { failed(error); }
}

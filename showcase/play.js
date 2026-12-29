// The simulator to play with: drag the board or the block, and let the arm go for it. A skill needs the camera pictures that
// only the full simulator makes, so its runs are recordings (k1_agent/record.py), with the board or the block in one of four places.
import {openRecording, openWorld} from "./player.js";
import {prepare, runTick, stepToward} from "./sim.js";
import {View} from "./draw.js";

const $ = (id) => document.getElementById(id);
const FIRST = "sophia";                 // the scene the page opens with: "sophia" (the dev board) or "tabletop" (a block)
const WORDS = {
  sophia: {title: "Move the board, then press reset", go: "Press reset", swap: "Use a block instead", thing: "board",
    skill: "A program finds the board with the camera (recording, double speed).", goSkill: "Press reset", tapes: "press"},
  tabletop: {title: "Move the block, then pick it up", go: "Pick it up", swap: "Use the dev board instead", thing: "block",
    skill: "A program written by an AI finds the block with the camera, and stacks it on the blue one (recording, double speed).", goSkill: "Stack it", tapes: "stack"},
};
const MOST = 0.04, TICK = 0.05;         // how far from its saved place a thing may go, m; and s between commands
const name = (target) => target.toUpperCase().replace("_", " ");
const worlds = {}, tapes = {};
let view, world, live = null, wanted = null, gripper = 1, running = false, cancelled = false;
let place = {x: 0, y: 0, yaw: 0}, moved = false, held = null, chosen = 0;

const tell = (text) => { if ($("says").textContent !== text) $("says").textContent = text; };
const color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const who = () => document.querySelector("[name=who]:checked").value;

async function openScene(scene) {
  if (!worlds[scene]) tell("Loading the simulator (about 5 MB)…");
  world = worlds[scene] ??= await openWorld(scene);
  const words = WORDS[scene], {about} = world;
  $("title").textContent = words.title; $("swap").textContent = words.swap;
  view.load(world);
  const [x, y] = about.subject.xyz, half = (about.subject.size || [])[0] / 2;
  view.mark(world.board ? [[0, 0], [about.size[0], 0], about.size, [0, about.size[1]]].map(([a, b]) => world.onBoard(about.subject, a, b, 0)) :
    [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [x + a * half, y + b * half]), 0.0016, color("--ink"));
  $("skill-about").textContent = words.skill;
  chosen = 0;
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
  $("back").disabled = running || !away || who() === "skill";
  view.outline.visible = away;
}
function putBack() {
  live = null;
  world.change({});
  world.place(world.about.overview, 1);
  put(0, 0, 0);
  tell(`This is the saved position. Now move the ${WORDS[world.about.scene].thing}.`);
}
function hasMoved() {
  moved = true;
  tell(who() === "taught" ? "The arm will go to the outline, the saved position." : "The arm will go to the new position.");
}

function drag(canvas) {
  // these listeners come before the ones that turn the view
  canvas.addEventListener("pointerdown", (e) => {
    const at = !running && world && view.touches(e);
    if (!at) return;
    if (who() === "skill") return tell("The skill is a recording. Pick one of the four places.");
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
  if (running || !world || who() === "skill") return;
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
  busy(true);
  openScene(world.about.scene === "sophia" ? "tabletop" : "sophia").then(() => { busy(false); showPlace(); if (who() === "skill") return choose(0); }).catch(failed);
});
for (const r of document.querySelectorAll("[name=who]")) r.addEventListener("change", () => {
  showWays();
  busy(false);
  if (who() === "skill") choose(chosen); else { showPlace(); hasMoved(); }
});

// ---- the skill's recordings ----

function showWays() {
  const skill = who() === "skill";
  $("places").hidden = !skill;
  $("nudge").hidden = skill;
}
async function choose(i) {
  chosen = i;
  const {tapes: kind, thing} = WORDS[world.about.scene], name = `${kind}-${i + 1}`;
  [...$("places").children].forEach((b, k) => b.setAttribute("aria-pressed", k === i));
  busy(true);
  try {
    const tape = await (tapes[name] ??= openRecording(name)), {x, y, yaw} = tape.change;
    put(x, y, yaw);
    moved = true;
    tell(`The skill doesn't know where the ${thing} is. It has to look.`);
  } catch (e) { tapes[name] = undefined; tell(`The recording could not be loaded: ${e.message}`); }
  busy(false);
  showPlace();
}
[...$("places").children].forEach((b, i) => b.addEventListener("click", () => choose(i)));
function caption(tape, seconds) {
  if (!world.board) {
    if (seconds >= tape.length) return tape.ok ? "Done. The red block is on the blue one." : "Failed. The red block is not on the blue one.";
    const step = tape.events.findLast(([t]) => t <= seconds)?.[1] || "";
    return step.startsWith("picking") ? "Found it. Picking it up…" : step.startsWith("carrying") ? "Carrying it to the blue block…" :
      step.startsWith("letting") ? "Letting go…" : step.startsWith("measuring") ? "Checking the result with the camera…" : "Looking for the blocks…";
  }
  if (seconds >= tape.length) return tape.ok ? "Pressed RST. The skill found the board by itself." : "Missed. The skill did not press RST.";
  const past = (word) => tape.events.some(([t, text]) => t <= seconds && text.includes(word));
  if (past("booted")) return "Checking the lights…";
  if (past("rst pressed")) return "Pressed RST.";
  if (!past("board moved")) return "Looking for the board…";
  const {moved_x_mm: x, moved_y_mm: y, turned_deg: turned} = tape.returned;
  return `Found it: moved ${Math.round(Math.hypot(x, y))} mm, turned ${Math.round(Math.abs(turned))}°.`;
}
function playTape(passed) {                             // at double speed
  const {tape} = live, end = cancelled || (live.time += 2 * passed) >= tape.length;
  tape.pose(world, live.time);
  if (world.board) world.board.lit = new Set(tape.lights.findLast(([t]) => t <= live.time)?.[1] || []);
  tell(cancelled ? "Stopped." : caption(tape, live.time));
  if (!end) return;
  world.target = world.joints();
  world.data.qvel.fill(0);
  wanted = [...world.target];
  live = null;
  busy(false);
  showPlace();
}

// ---- one go, live ----

function start(spec) {
  if (running) return;
  const script = prepare(world, spec, place);
  if (!script) { put(place.x, place.y, place.yaw); return tell("It's out of the arm's reach there. Move it closer to the outline."); }
  live = {script, spec};
  cancelled = false;
  busy(true);
  tell(world.board ? "Pressing…" : "Picking it up…");
}
async function playSkill() {
  const tape = await tapes[`${WORDS[world.about.scene].tapes}-${chosen + 1}`];
  if (!tape || running) return;
  put(place.x, place.y, place.yaw);
  live = {tape, time: 0};
  cancelled = false;
  busy(true);
}
$("go").addEventListener("click", () => {
  if (live) { cancelled = true; return; }
  moved = true;
  if (who() === "skill") return playSkill();
  start({scene: world.about.scene, target: world.board ? "rst" : world.about.targets[0], who: who()});
});
function verdict({ok, outcome}, spec) {
  const {about} = world;
  if (ok) return world.board ? `Pressed ${name(spec.target)}.${spec.target === "rst" ? " The chip restarts." : ""}` : "Got it. The block is off the table.";
  if (spec.who === "exact" || Math.hypot(place.x, place.y) < 0.0005) return world.board ? `Missed: ${outcome}.` : "Missed: the block is still on the table.";
  if (!world.board) return `Missed. The block is ${Math.round(Math.hypot(place.x, place.y) * 1000)} mm from where the arm closed.`;
  const [a, b] = [about.subject, world.moved].map((p) => world.onBoard(p, ...about.buttons[spec.target], 0));
  return `${outcome === "missed" ? "Missed" : outcome[0].toUpperCase() + outcome.slice(1) + " instead"}. ${name(spec.target)} is ${Math.round(Math.hypot(a[0] - b[0], a[1] - b[1]) * 1000)} mm from where the arm went.`;
}

function busy(on) {
  running = on;
  for (const b of document.querySelectorAll("#swap, #back, #places button, [data-nudge], [name=who]")) b.disabled = on;
  $("go").disabled = on && !live;
  $("go").textContent = live ? "Stop" : WORDS[world.about.scene][who() === "skill" ? "goSkill" : "go"];
}

// ---- drawing ----

let clock = 0, near = true;
function frame(now) {
  requestAnimationFrame(frame);
  if (!world || !(near || live) ) return;
  now /= 1000;
  clock = Math.max(clock, now - 0.15);                  // after a pause, don't race to catch up
  if (live?.tape) { playTape(now - clock); clock = now; }
  while (clock < now) {
    if (live) {
      runTick(world, live.script);
      if (live.script.done || cancelled) {
        tell(cancelled ? "Stopped." : verdict(world.judge(live.spec), live.spec));
        wanted = [...world.target]; gripper = world.gripper; live = null;
        busy(false);
        showPlace();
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
    view = new View($("view"), {background: color("--table"), lines: color("--grid"), haze: [0.9, 1.6], inset: narrow ? 0.3 : 0.17,
      from: narrow ? [0.8, -0.5, 0.46] : [0.8, -0.62, 0.42], at: narrow ? [0.15, 0, 0.13] : [0.1, -0.16, 0.13]});
    drag($("view"));
    new IntersectionObserver((entries) => { near = entries.at(-1).isIntersecting; }).observe($("view"));
    await openScene(FIRST);
    $("hint").textContent = "Drag me";
    $("wrist").hidden = false;
    if (narrow) $("wrist").style.top = `${$("view").offsetTop + 14}px`;
    busy(false);
    showPlace();
    requestAnimationFrame(frame);
  } catch (error) { failed(error); }
}

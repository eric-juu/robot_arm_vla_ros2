// The simulator to play with: drag the board or the block, and let the arm go for it.
import {openWorld} from "./player.js";
import {prepare, runTick, stepToward} from "./sim.js";
import {View} from "./draw.js";

const $ = (id) => document.getElementById(id);
const FIRST = "sophia";                 // the scene the page opens with: "sophia" (the dev board) or "tabletop" (a block)
const WORDS = {
  sophia: {title: "Move the board, then press reset", go: "Press reset", swap: "Use a block instead", thing: "board"},
  tabletop: {title: "Move the block, then pick it up", go: "Pick it up", swap: "Use the dev board instead", thing: "block"},
};
const MOST = 0.04, TICK = 0.05;         // how far from its saved place a thing may go, m; and s between commands
const name = (target) => target.toUpperCase().replace("_", " ");
const worlds = {};
let view, world, live = null, wanted = null, gripper = 1, running = false, cancelled = false;
let place = {x: 0, y: 0, yaw: 0}, moved = false, held = null;

const tell = (text) => { if ($("says").textContent !== text) $("says").textContent = text; };
const who = () => document.querySelector("[name=who]:checked").value;

async function openScene(scene) {
  if (!worlds[scene]) tell("Loading the simulator (about 5 MB)…");
  world = worlds[scene] ??= await openWorld(scene);
  const words = WORDS[scene], {about} = world;
  $("title").textContent = words.title; $("go").textContent = words.go; $("swap").textContent = words.swap;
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
  busy(true);
  openScene(world.about.scene === "sophia" ? "tabletop" : "sophia").catch(failed).finally(() => { busy(false); showPlace(); });
});
for (const r of document.querySelectorAll("[name=who]")) r.addEventListener("change", () => { if (world && !running) hasMoved(); });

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
$("go").addEventListener("click", () => {
  if (live) { cancelled = true; return; }
  moved = true;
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
  for (const b of document.querySelectorAll("#swap, #back, [data-nudge]")) b.disabled = on;
  $("go").disabled = on && !live;
  $("go").textContent = live ? "Stop" : WORDS[world.about.scene].go;
}

// ---- drawing ----

let clock = 0, near = true;
function frame(now) {
  requestAnimationFrame(frame);
  if (!world || !(near || live) ) return;
  now /= 1000;
  clock = Math.max(clock, now - 0.15);                  // after a pause, don't race to catch up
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
    view = new View($("view"), {background: getComputedStyle(document.documentElement).getPropertyValue("--table").trim(), haze: [0.9, 1.6], inset: narrow ? 0.3 : 0.17,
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

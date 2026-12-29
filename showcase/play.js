// The simulator at the top: a skill's program finds the board or the block with the camera, wherever it is. The program needs
// the camera pictures that only the full simulator makes, so its runs are recordings (k1_agent/record.py), from four places.
import {openRecording, openWorld} from "./player.js";
import {View} from "./draw.js";

const $ = (id) => document.getElementById(id);
const FIRST = "sophia", SPEED = 2;      // the scene the page opens with: "sophia" (the dev board) or "tabletop" (a block)
const WORDS = {
  sophia: {title: "Find the board and press reset", about: "The board has been moved. A program finds it with the camera on the arm's wrist.",
    where: "Where is the board?", go: "Press reset", swap: "Show the blocks", tapes: "press"},
  tabletop: {title: "Find the red block and stack it", about: "A program written by an AI finds the blocks with the camera on the arm's wrist.",
    where: "Where is the red block?", go: "Stack it", swap: "Show the dev board", tapes: "stack"},
};
const scenes = {}, tapes = {}, places = [...$("places").querySelectorAll("button")];
let view, world, words, tape = null, time = 0, plays = false, near = true;

const tell = (text) => { if ($("says").textContent !== text) $("says").textContent = text; };
const label = () => { $("go").textContent = plays ? "Stop" : words.go; };
function lock(on) { for (const b of [...places, $("go"), $("swap")]) b.disabled = on; }

async function openScene(scene) {
  world = await (scenes[scene] ??= openWorld(scene));
  words = WORDS[scene];
  view.load(world);
  for (const id of ["title", "about", "where", "swap"]) $(id).textContent = words[id];
  await choose(0);
}

async function choose(i) {
  const name = `${words.tapes}-${i + 1}`;
  tape = await (tapes[name] ??= openRecording(name));
  world.change(tape.change);
  places.forEach((b, k) => b.setAttribute("aria-pressed", k === i));
  plays = false;
  show(0);
  label();
  tell("");
}

function show(seconds) {
  time = seconds;
  tape.pose(world, time);
  if (world.board) world.board.lit = new Set(tape.lights.findLast(([t]) => t <= time)?.[1] || tape.lights[0][1]);
}

function caption() {
  const over = time >= tape.length, past = (word) => tape.events.some(([t, text]) => t <= time && text.includes(word));
  if (!world.board) {
    if (over) return tape.ok ? "Done. The red block is on the blue one." : "Failed. The red block is not on the blue one.";
    return past("measuring") ? "Checking the result…" : past("letting go") ? "Letting go…" : past("carrying") ? "Carrying it to the blue block…" :
      past("picking") ? "Found it. Picking it up…" : "Looking for the blocks…";
  }
  if (over) return tape.ok ? "Done. The button was pressed and the chip restarted." : "Failed. The button was not pressed.";
  return past("booted") ? "Checking the lights…" : past("rst pressed") ? "Pressed." : past("board moved") ? "Found it. Going to the button…" : "Looking for the board…";
}

// anything that has to load first: the buttons wait, and a failure is shown
async function wait(work) {
  lock(true);
  try { await work; } catch (error) {
    console.error(error);
    return tell(`This could not be loaded: ${error.message}`);
  }
  lock(false);
}
places.forEach((b, i) => b.addEventListener("click", () => wait(choose(i))));
$("swap").addEventListener("click", () => { plays = false; wait(openScene(world.about.scene === "sophia" ? "tabletop" : "sophia")); });
$("go").addEventListener("click", () => {
  plays = !plays;
  if (plays) show(0); else tell("Stopped.");
  label();
});

export async function startPlay() {
  const color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim(), narrow = innerWidth < 900;
  await wait((async () => {
    view = new View($("view"), {background: color("--table"), lines: color("--grid"), haze: [0.9, 1.6], inset: narrow ? 0.3 : 0.17,
      from: narrow ? [0.8, -0.5, 0.46] : [0.8, -0.62, 0.42], at: narrow ? [0.15, 0, 0.13] : [0.1, -0.16, 0.13]});
    new IntersectionObserver((entries) => { near = entries.at(-1).isIntersecting; }).observe($("view"));
    await openScene(FIRST);
    $("wrist").hidden = false;
    if (narrow) $("wrist").style.top = `${$("view").offsetTop + 14}px`;
    let before = performance.now();
    requestAnimationFrame(function frame(now) {
      requestAnimationFrame(frame);
      const passed = Math.min((now - before) / 1000, 0.5);
      before = now;
      if (!near) return;                    // it waits while nobody looks
      if (plays) {
        show(Math.min(time + SPEED * passed, tape.length));
        tell(caption());
        if (time >= tape.length) { plays = false; label(); }
      }
      view.draw(world);
    });
  })());
}

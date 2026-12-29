// The tower demo: two recorded programs on the same blocks, on one timeline.
import {View} from "./draw.js";
import {openRecording, openWorld} from "./player.js";

const $ = (id) => document.getElementById(id);
const ENDS = {ok: "Tower", "no tower": "No tower", "only blue on green": "Only blue on green"};

// a lane of the timeline: a bar for as long as the gripper holds a block
function lane(place, tape, length) {
  const bars = [];
  for (const [t, what] of tape.events) {
    const color = what.split(" ").at(-1);
    if (what.startsWith("lifts")) bars.push({color, from: t, to: tape.length});
    else { const open = bars.findLast((b) => b.color === color); if (open) open.to = t; }
  }
  const at = (t) => `${100 * t / length}%`;
  const line = Object.assign(document.createElement("i"), {className: "ran"}), end = place.nextElementSibling;
  end.textContent = ENDS[tape.outcome] || tape.outcome;
  line.style.width = at(tape.length);
  place.replaceChildren(line, ...bars.map((b) => {
    const bar = Object.assign(document.createElement("i"), {className: b.color});
    bar.style.left = at(b.from); bar.style.width = at(b.to - b.from);
    return bar;
  }));
  place.setAttribute("role", "img");
  place.setAttribute("aria-label", `${tape.events.map(([t, what]) => `${Math.round(t)} s: ${what}`).join(", ")}. ${Math.round(tape.length)} s: ${end.textContent}.`);
}

export async function startTower(story) {
  const world = await openWorld("tower"), table = getComputedStyle(document.documentElement).getPropertyValue("--table").trim();
  const looks = {background: table, haze: [0.9, 1.5], from: [0.74, -0.5, 0.42], at: [0.14, 0, 0.125]}, sides = {old: new View($("old"), looks), new: new View($("new"), looks)};
  const seen = new Set(), watcher = new IntersectionObserver((entries) => { for (const e of entries) seen[e.isIntersecting ? "add" : "delete"](e.target); });
  for (const v of Object.values(sides)) { v.load(world); watcher.observe(v.canvas); }

  const tapes = {};
  let layout = null, time = 0, plays = false, length = 1;
  const button = () => { $("tower-play").textContent = plays ? "Pause" : time >= length ? "Play again" : "Play"; };
  async function choose(name) {
    plays = false;
    tapes[name] ??= Promise.all([openRecording(`old-${name}`), openRecording(`new-${name}`)]);
    const [a, b] = await tapes[name];
    for (const x of document.querySelectorAll("[data-layout]")) x.setAttribute("aria-pressed", x.dataset.layout === name);
    layout = {old: a, new: b};
    length = Math.max(a.length, b.length);
    time = 0;
    $("scrub").max = length;
    lane($("old-lane"), a, length); lane($("new-lane"), b, length);
    const score = story.old_new.layouts[name];
    $("layout-score").textContent = `In the test on this layout, the first program worked ${score.old} of 4 times, and the repaired one ${score.new} of 4.`;
    button();
  }
  for (const b of document.querySelectorAll("[data-layout]")) b.addEventListener("click", () => choose(b.dataset.layout).catch((e) => { $("old-says").textContent = e.message; }));
  $("tower-play").addEventListener("click", () => { if (time >= length) time = 0; plays = !plays; button(); });
  $("scrub").addEventListener("input", () => { plays = false; time = +$("scrub").value; button(); });
  let linking = false;
  for (const [one, other] of [[sides.old, sides.new], [sides.new, sides.old]]) one.controls.addEventListener("change", () => {
    if (linking) return;
    linking = true;
    other.camera.position.copy(one.camera.position);
    other.controls.update();
    linking = false;
  });
  await choose("38");
  $("tower-play").disabled = false;

  let before = performance.now();
  requestAnimationFrame(function frame(now) {
    requestAnimationFrame(frame);
    const passed = Math.min((now - before) / 1000, 0.1);
    before = now;
    if (!seen.size) return;                 // it waits while nobody looks
    if (plays) { time = Math.min(time + passed * +$("speed").value, length); if (time >= length) { plays = false; button(); } }
    for (const [name, v] of Object.entries(sides)) {
      layout[name].pose(world, time);
      v.draw(world);
      const says = layout[name].happened(time), place = $(`${name}-says`);
      if (place.textContent !== says) place.textContent = says;
    }
    $("scrub").value = time;
    $("tower-clock").textContent = `${Math.round(time)} s`;
    $("scrub").setAttribute("aria-valuetext", `${Math.round(time)} seconds`);
  });
}

// The tower demo: two recorded programs on the same blocks, side by side.
import {View} from "./draw.js";
import {openRecording, openWorld} from "./player.js";

const $ = (id) => document.getElementById(id);
export async function startTower() {
  const world = await openWorld("tower"), color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const looks = {background: color("--table"), lines: color("--grid"), haze: [0.9, 1.5], from: [0.74, -0.5, 0.42], at: [0.14, 0, 0.125]}, sides = {old: new View($("old"), looks), new: new View($("new"), looks)};
  const seen = new Set(), watcher = new IntersectionObserver((entries) => { for (const e of entries) seen[e.isIntersecting ? "add" : "delete"](e.target); });
  for (const v of Object.values(sides)) { v.load(world); watcher.observe(v.canvas); }

  const [old, repaired] = await Promise.all([openRecording("old-38"), openRecording("new-38")]), tapes = {old, new: repaired};
  const length = Math.max(old.length, repaired.length);
  let time = 0, plays = false;
  $("scrub").max = length;
  const button = () => { $("tower-play").textContent = plays ? "Pause" : time >= length ? "Play again" : "Play"; };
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
  $("tower-play").disabled = false;

  let before = performance.now();
  requestAnimationFrame(function frame(now) {
    requestAnimationFrame(frame);
    const passed = Math.min((now - before) / 1000, 0.1);
    before = now;
    if (!seen.size) return;                 // it waits while nobody looks
    if (plays) { time = Math.min(time + 2 * passed, length); if (time >= length) { plays = false; button(); } }
    for (const [name, v] of Object.entries(sides)) {
      tapes[name].pose(world, time);
      v.draw(world);
      const says = tapes[name].happened(time), place = $(`${name}-says`);
      if (place.textContent !== says) place.textContent = says;
    }
    $("scrub").value = time;
    $("scrub").setAttribute("aria-valuetext", `${Math.round(time)} seconds`);
  });
}

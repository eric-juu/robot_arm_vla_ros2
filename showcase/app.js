// The page's story: the opening, the job's log, the comparison, the skills and the results. The simulator to play with is
// in try.js, and only loads when it comes near.
import {View} from "./draw.js";
import {get, openRecording, openWorld} from "./player.js";

const $ = (id) => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
const TABLE = getComputedStyle(document.documentElement).getPropertyValue("--table").trim();

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}
const seen = new Map();             // element -> is it on the screen?
const watcher = new IntersectionObserver((entries) => { for (const e of entries) seen.set(e.target, e.isIntersecting); }, {rootMargin: "80px"});

// ---- an attempt: all its pictures in a strip, the chosen one large ----

function player(place, attempt, number, first) {
  const shown = attempt.pictures, picture = el("img", {width: 480, height: 360, loading: "lazy"}), note = el("blockquote"), at = el("span", {className: "at"});
  const slider = el("input", {type: "range", min: 0, max: shown.length - 1, step: 1, ariaLabel: `Pictures of try ${number}`});
  const play = el("button", {type: "button", textContent: "Play"});
  const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  const thumbs = shown.map((p, i) => {                  // for the mouse; the slider does the same for the keyboard
    const button = el("button", {type: "button", tabIndex: -1, onclick: () => { stop(); show(i); }}, el("img", {src: `story/${p.image}`, alt: "", loading: "lazy", width: 96, height: 72}));
    return button;
  });
  let timer = null;
  const show = (i) => {
    const p = shown[i];
    slider.value = i;
    picture.src = `story/${p.image}`;
    picture.alt = `What the wrist camera saw ${clock(p.at)} minutes into try ${number}`;
    note.textContent = p.note ? `“${p.note}”` : "The first look at the table.";
    at.textContent = `${clock(p.at)} into try ${number}, move ${p.move}`;
    slider.setAttribute("aria-valuetext", `${clock(p.at)}: ${note.textContent}`);
    thumbs.forEach((t, k) => t.classList.toggle("now", k === i));
  };
  const stop = () => { clearInterval(timer); timer = null; play.textContent = "Play"; };
  play.addEventListener("click", () => {
    if (timer) return stop();
    if (+slider.value === shown.length - 1 || !play.dataset.used) show(0);
    play.dataset.used = "yes";
    play.textContent = "Pause";
    timer = setInterval(() => { if (+slider.value >= shown.length - 1) stop(); else show(+slider.value + 1); }, number === 3 ? 900 : 2200);
  });
  slider.addEventListener("input", () => { stop(); show(+slider.value); });
  const strip = el("div", {className: "strip"}, ...thumbs);
  strip.setAttribute("aria-hidden", "true");
  place.append(picture, el("div", {className: "said"}, at, note), strip, el("div", {className: "controls"}, play, slider));
  show(shown.findIndex((p) => p.move === first));
}

// ---- how a try ended, drawn with the blocks themselves ----

const ENDS = {ok: "a tower", two: "blue on green, without red", none: "no tower"};
const endOf = (outcome) => outcome === "ok" ? "ok" : outcome === "only blue on green" || outcome === "red still in the gripper" ? "two" : "none";
function tower(end) {
  const places = {ok: [[9, 17], [9, 9], [9, 1]], two: [[4, 17], [4, 9], [16, 17]], none: [[0, 17], [18, 17], [9, 17]]}[end];
  const make = (tag, attributes) => { const n = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attributes)) n.setAttribute(k, v); return n; };
  const svg = make("svg", {viewBox: "-1 0 28 27", class: "tower", "aria-hidden": "true"});
  ["green", "blue", "red"].forEach((c, i) => svg.append(make("rect", {x: places[i][0], y: places[i][1], width: 8, height: 8, class: c})));
  svg.append(make("line", {x1: -1, x2: 27, y1: 25.6, y2: 25.6}));
  return svg;
}
function towers(place, outcomes, label) {
  place.replaceChildren(...outcomes.map((o) => tower(endOf(o))));
  place.setAttribute("aria-label", label);
}

// ---- skills and results ----

function skills(story) {
  const tested = story.job.test, both = (v) => story.old_new.hard[v].map((n, i) => n + story.old_new.other[v][i]);
  const list = [
    ["job", "stack-three-blocks", "Gemini 4 Neon", `${tested.filter(Boolean).length} of ${tested.length}`, "The one from the job above. Finds the blocks, builds the tower, and checks it from two sides."],
    ["neon-new", "build-gbr-tower, repaired", "Gemini 4 Neon", both("new").join(" of "), "Measures how each block is turned, and corrects for the arm's sag."],
    ["neon-old", "build-gbr-tower, first version", "Gemini 4 Neon", both("old").join(" of "), "The same task before the repair, on the same layouts, a third of them hard ones."],
    ["opus", "stack-green-blue-red", "Opus 5.6", story.opus_test.join(" of "), "Can also finish a tower that is half built."],
  ];
  $("skill-list").append(...list.map(([file, name, by, score, about]) => {
    const note = el("pre", {tabIndex: 0, textContent: "Loading…"}), code = el("pre", {tabIndex: 0, textContent: "Loading…"});
    const box = el("details", {className: "skill"}, el("summary", {}, el("strong", {textContent: name}), el("span", {textContent: about}),
      el("span", {className: "small", textContent: `Written by ${by}`}), el("span", {className: "score", textContent: score}, el("small", {textContent: " without AI"}))),
      el("div", {className: "codes"}, el("div", {}, el("h4", {textContent: "The note"}), note), el("div", {}, el("h4", {textContent: "The program"}), code)));
    box.addEventListener("toggle", async () => {
      if (!box.open || box.dataset.loaded) return;
      box.dataset.loaded = "yes";
      for (const [place, ending] of [[note, "md"], [code, "py"]]) {
        try { place.textContent = await (await get(`story/skills/${file}.${ending}`)).text(); } catch (e) { place.textContent = e.message; delete box.dataset.loaded; }
      }
    });
    return box;
  }));
}

function results(rows) {
  const most = Math.max(...rows.map((r) => r.cost));
  $("result-table").append(el("thead", {}, el("tr", {}, ...["Model", "Skill", "Worked", "Cost of one try", "Time"].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...rows.map((r) => {
      const dots = el("span", {className: "towers"}, ...r.outcomes.map((o) => tower(endOf(o))));
      const bar = el("i", {className: r.skill ? "cost on" : "cost"});
      bar.style.width = `${100 * r.cost / most}%`;
      return el("tr", {}, el("th", {scope: "row", textContent: r.model}), el("td", {textContent: r.skill || "none"}), el("td", {}, dots, ` ${r.worked} of ${r.tries}`),
        el("td", {className: "bars"}, el("span", {className: "track"}, bar), `$${r.cost.toFixed(2)}`),
        el("td", {textContent: r.seconds < 120 ? `${r.seconds} s` : `${(r.seconds / 60).toFixed(1)} min`}));
    })));
}

// ---- the evening's clock: which part is being read ----

function followClock() {
  const parts = [...document.querySelectorAll(".log article")], spans = [...document.querySelectorAll(".spans a")];
  const look = () => {
    const now = Math.max(0, parts.findLastIndex((p) => p.getBoundingClientRect().top < innerHeight * 0.4));
    spans.forEach((s, i) => { if (i === now) s.setAttribute("aria-current", "step"); else s.removeAttribute("aria-current"); });
    $("clock-now").textContent = spans[now].getAttribute("aria-label");
  };
  addEventListener("scroll", look, {passive: true});
  look();
}

// ---- the recordings ----

async function recordings(story) {
  const narrow = innerWidth < 760;
  const [world, hero] = await Promise.all([openWorld("tower"), openRecording("hero")]);
  const top = new View($("hero"), {inset: false, background: TABLE, haze: [1.05, 1.5], from: narrow ? [0.86, -0.56, 0.52] : [0.76, -0.62, 0.4], at: narrow ? [0.15, 0, 0.09] : [0.1, -0.2, 0.13]});
  const looks = {inset: false, background: TABLE, haze: [1, 1.5], from: [0.7, -0.5, 0.42], at: [0.16, 0, 0.11]};
  const sides = {old: new View($("old"), looks), new: new View($("new"), looks)};
  for (const v of [top, ...Object.values(sides)]) { v.load(world); watcher.observe(v.canvas); }
  $("hero-note").textContent = "A recording at double speed. Drag to look around.";

  let heroPlays = !still, heroTime = still ? hero.length : 0;
  const heroButton = () => { $("hero-play").textContent = heroPlays ? "Pause" : "Play"; };
  $("hero-play").hidden = false;
  $("hero-play").addEventListener("click", () => { heroPlays = !heroPlays; if (heroPlays && heroTime >= hero.length) heroTime = 0; heroButton(); });
  $("hero-scrub").max = hero.length;
  $("hero-scrub").addEventListener("input", () => { heroPlays = false; heroTime = +$("hero-scrub").value; heroButton(); });
  heroButton();

  const tapes = {};
  let layout = null, time = 0, plays = false, length = 1;
  const button = () => { $("play").textContent = plays ? "Pause" : time >= length ? "Play again" : "Play"; };
  async function choose(name) {
    plays = false;
    for (const b of document.querySelectorAll("[data-layout]")) b.setAttribute("aria-pressed", b.dataset.layout === name);
    tapes[name] ??= Promise.all([openRecording(`old-${name}`), openRecording(`new-${name}`)]);
    const [a, b] = await tapes[name];
    layout = {old: a, new: b};
    length = Math.max(a.length, b.length);
    time = 0;
    $("scrub").max = length;
    const score = story.old_new.layouts[name];
    $("layout-score").textContent = `In the test on this layout, the first program worked ${score.old} of 4 times, and the repaired one ${score.new} of 4.`;
    button();
  }
  for (const b of document.querySelectorAll("[data-layout]")) b.addEventListener("click", () => choose(b.dataset.layout).catch(failed));
  $("play").addEventListener("click", () => { if (!layout) return; if (time >= length) time = 0; plays = !plays; button(); });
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

  let before = performance.now();
  const frame = (now) => {
    requestAnimationFrame(frame);
    const passed = Math.min((now - before) / 1000, 0.1);
    before = now;
    if (seen.get(top.canvas)) {
      if (heroPlays) heroTime = heroTime > hero.length + 6 ? 0 : heroTime + 2 * passed;       // it waits a moment at the end
      hero.pose(world, heroTime);
      top.draw(world);
      $("hero-scrub").value = heroTime;
      const says = hero.happened(heroTime);
      if ($("hero-says").textContent !== says) $("hero-says").textContent = says;
    }
    if (plays) { time = Math.min(time + passed * +$("speed").value, length); if (time >= length) { plays = false; button(); } }
    for (const [name, v] of Object.entries(sides)) {
      if (!seen.get(v.canvas)) continue;
      layout[name].pose(world, time);
      v.draw(world);
      const says = layout[name].happened(time), place = $(`${name}-says`);
      if (place.textContent !== says) place.textContent = says;
    }
    $("scrub").value = time;
  };
  requestAnimationFrame(frame);
}

function failed(error) {
  console.error(error);
  $("hero-note").textContent = `The 3D view could not start: ${error.message}. The rest of the page works without it.`;
}

$("hero-play").hidden = true;
try {
  const story = await (await get("story/story.json")).json(), {job} = story;
  const telling = [35, 34, 226];                        // the move whose picture says most about each try
  for (const place of document.querySelectorAll("[data-attempt]")) player(place, job.attempts[place.dataset.attempt], +place.dataset.attempt + 1, telling[place.dataset.attempt]);
  const ended = job.practice.outcomes;
  $("key").append(...Object.entries(ENDS).map(([end, text]) => el("span", {}, tower(end), text)));
  towers($("practice"), ended, `${ended.filter((o) => o === "ok").length} of ${ended.length} practice layouts ended with a tower, most of them after the 15th`);
  towers($("test"), job.test.map((ok) => ok ? "ok" : "no tower"), `${job.test.filter(Boolean).length} of ${job.test.length} test layouts worked`);
  $("grasp-old").textContent = story.grasp.old;
  $("grasp-new").textContent = story.grasp.new;
  skills(story);
  results(story.results);
  followClock();
  recordings(story).catch(failed);
} catch (error) { failed(error); }

new IntersectionObserver((entries, me) => {
  if (!entries.some((e) => e.isIntersecting)) return;
  me.disconnect();
  import("./try.js");
}, {rootMargin: "600px"}).observe($("try"));

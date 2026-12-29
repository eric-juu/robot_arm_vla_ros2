// The page: the learning loop and the results. The simulator is in play.js and the tower demo in tower.js; that one only
// loads when it comes near.
import {get} from "./player.js";
import {startPlay} from "./play.js";

const $ = (id) => document.getElementById(id);
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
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
function towers(outcomes, label) {
  const box = el("div", {className: "towers", role: "img"}, ...outcomes.map((o) => tower(endOf(o))));
  box.setAttribute("aria-label", label);
  return box;
}

// ---- the loop: each step with what it left behind ----

const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

// an attempt's pictures, one at a time
function pictures(attempt, first, ...above) {
  const shown = attempt.pictures, picture = el("img", {width: 480, height: 360}), note = el("blockquote"), at = el("p", {className: "small"});
  const slider = el("input", {type: "range", min: 0, max: shown.length - 1, step: 1, ariaLabel: "Pictures of this try"});
  const show = () => {
    const p = shown[slider.value];
    picture.src = `story/${p.image}`;
    picture.alt = `What the wrist camera saw ${clock(p.at)} minutes into the try`;
    note.textContent = p.note ? `“${p.note}”` : "The first look at the table.";
    at.textContent = `The AI's own note, ${clock(p.at)} into the try, at move ${p.move}`;
    slider.setAttribute("aria-valuetext", `${clock(p.at)}: ${note.textContent}`);
  };
  slider.value = Math.max(0, shown.findIndex((p) => p.move === first));
  slider.addEventListener("input", show);
  show();
  return el("div", {className: "seen"}, picture, el("div", {}, ...above, note, at, slider));
}
function file(path) {
  const box = el("pre", {tabIndex: 0, textContent: "Loading…"});
  get(path).then((r) => r.text()).then((text) => { box.textContent = text; }, (e) => { box.textContent = e.message; });
  return box;
}
const said = (entry) => entry.text.split("the camera check says: ")[1];

function evidence(step, {job}) {
  const {attempts, practice, test, log} = job, tries = log.filter((l) => l.kind === "attempt"), p = (text) => el("p", {textContent: text});
  switch (step) {
    case "try": {
      const place = el("div"), choice = el("div", {className: "choice", role: "group", ariaLabel: "Which try"});
      const pick = (i) => { place.replaceChildren(pictures(attempts[i], 34, choice)); [...choice.children].forEach((b, k) => b.setAttribute("aria-pressed", k === i)); };
      choice.append(...["First try", "Second try"].map((textContent, i) => el("button", {type: "button", textContent, onclick: () => pick(i)})));
      pick(0);
      return [p("The AI gets the instruction and the wrist camera, and moves the arm in small steps. Both tries were stopped when they had cost $2."), place];
    }
    case "check": return [p("The AI says whether it is done, and a separate camera check has to agree. After two failures, practice starts."),
      el("ol", {className: "verdicts"}, ...tries.map((t) => el("li", {}, tower(t.text.startsWith("Worked") ? "ok" : "none"), el("span", {}, el("strong", {textContent: t.text.startsWith("Worked") ? "AI: done" : "AI: not done"}), ` Camera: ${said(t)}`))))];
    case "practise": {
      const worked = practice.outcomes.filter((o) => o === "ok").length;
      return [p("A stronger model writes a program, tries it and fixes it. This took 70 attempts, 56 minutes and $4.74."),
        towers(practice.outcomes, `${worked} of ${practice.outcomes.length} practice layouts ended with a tower, most of them after the 15th`),
        el("p", {className: "key"}, ...Object.entries(ENDS).map(([end, text]) => el("span", {}, tower(end), text))),
        el("p", {className: "small", textContent: "Some of the later failures were on purpose, to test whether the program notices a wrong tower."})];
    }
    case "test": return [p("The program runs without an AI from 20 new starts. It has to build at least 18 towers, and never say “done” when it isn't. This one built all 20."),
      towers(test.map((ok) => ok ? "ok" : "no tower"), `${test.filter(Boolean).length} of ${test.length} test layouts worked`)];
    case "save": return [p("The program is saved as a skill, with a note for the next AI. No person edited it."),
      el("div", {className: "codes"}, el("div", {}, el("h3", {textContent: "The note"}), file("story/skills/job.md")), el("div", {}, el("h3", {textContent: "The program"}), file("story/skills/job.py")))];
    case "again": return [p("The cheap model runs the saved program. The tower is done in 90 seconds, for 8 cents."), pictures(attempts[2], 226)];
  }
}

function loop(story) {
  const tabs = [...document.querySelectorAll("[data-step]")];
  const open = (tab, focus) => {
    for (const t of tabs) { t.setAttribute("aria-selected", t === tab); t.tabIndex = t === tab ? 0 : -1; }
    $("evidence").setAttribute("aria-labelledby", tab.id);
    $("evidence").replaceChildren(...evidence(tab.dataset.step, story));
    if (focus) tab.focus();
  };
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => open(tab));
    tab.addEventListener("keydown", (e) => {
      const to = {ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: tabs.length - 1}[e.key];
      if (to !== undefined) { e.preventDefault(); open(tabs[(to + tabs.length) % tabs.length], true); }
    });
  });
  open(tabs[0]);
}

function results(rows) {
  const most = Math.max(...rows.map((r) => r.cost));
  $("result-table").append(el("thead", {}, el("tr", {}, ...["Model", "Skill", "Worked", "Cost of one try", "Time"].map((t) => el("th", {scope: "col", textContent: t})))),
    el("tbody", {}, ...rows.map((r) => {
      const bar = el("i", {className: r.skill ? "cost on" : "cost"});
      bar.style.width = `${100 * r.cost / most}%`;
      return el("tr", {}, el("th", {scope: "row", textContent: r.model}), el("td", {textContent: r.skill || "none"}),
        el("td", {}, el("span", {className: "towers"}, ...r.outcomes.map((o) => tower(endOf(o)))), ` ${r.worked} of ${r.tries}`),
        el("td", {className: "bars"}, el("span", {className: "track"}, bar), `$${r.cost.toFixed(2)}`),
        el("td", {textContent: r.seconds < 120 ? `${r.seconds} s` : `${(r.seconds / 60).toFixed(1)} min`}));
    })));
}

// ---- the menu at the side ----

function menu(open) {
  $("side").classList.toggle("open", open);
  $("handle").setAttribute("aria-expanded", open);
}
$("handle").addEventListener("click", () => menu(!$("side").classList.contains("open")));
$("menu").addEventListener("click", (e) => { if (e.target.closest("a")) menu(false); });
addEventListener("pointerdown", (e) => { if (!$("side").contains(e.target)) menu(false); }, {capture: true});
addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !$("side").classList.contains("open")) return;
  menu(false);
  $("handle").focus();
});

startPlay();
try {
  const story = await (await get("story/story.json")).json();
  loop(story);
  results(story.results);
  new IntersectionObserver((entries, me) => {
    if (!entries.some((e) => e.isIntersecting)) return;
    me.disconnect();
    import("./tower.js").then((m) => m.startTower()).catch((error) => {
      console.error(error);
      $("old-says").textContent = `The 3D view could not start: ${error.message}`;
      $("new-says").textContent = "";
    });
  }, {rootMargin: "600px"}).observe($("tower"));
} catch (error) {
  console.error(error);
  $("evidence").textContent = `The recorded job could not be loaded: ${error.message}`;
}

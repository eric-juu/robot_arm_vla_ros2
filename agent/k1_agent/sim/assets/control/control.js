// The simulator page's scene menu and the frozen-chip experiment (k1_agent/sim/control_page.py). Loaded after k1_web's app.js, whose `$` it uses.
const STEPS = [["running", "Counting"], ["frozen", "Frozen"], ["debugger", "Try the debugger"], ["press", "Press RST"],
  ["load", "Load the program"], ["rescued", "Counting again"]];
const DONE = {running: "froze", debugger: "debugger", press: "rst", load: "loaded", rescued: "rescued"};
const TASK = "The chip on the dev board may have stopped. Find out, and get it running again.";

function experimentText(e, watchdog) {
  const frozen = `Frozen for ${Math.floor(e.frozen_for || 0)} s. `;
  const help = watchdog ? "" : `To let an AI help, give it this task: “${TASK}”`;
  return {
    ready: `Press Start. The chip counts for ${e.freezes_in} seconds, then it freezes` +
      (watchdog ? ", and the arm brings it back." : ". Then an AI can bring it back."),
    running: `The chip is counting. It will freeze in ${e.freezes_in} s.`,
    frozen: frozen + (watchdog ? "The watchdog waits a few seconds to be sure." : help),
    press: frozen + "The debugger can't stop the chip" + (watchdog ? ", so the arm presses RST." : ". It needs RST."),
    load: frozen + "RST was pressed. The program has to be loaded again.",
    rescued: `Rescued in ${Math.round(e.frozen_for)} s. The experiment is over.`,
    failed: `Not rescued: ${e.why}. The experiment is over.`,
    spoiled: "The chip was restarted before it froze, so there is nothing to rescue. The experiment is over.",
  }[e.phase];
}

function showExperiment(e, watchdog) {
  $("experiment").hidden = !e;
  if (!e) return;
  const over = ["rescued", "failed", "spoiled"].includes(e.phase);
  $("experiment").dataset.phase = e.phase;
  $("experiment-start").textContent = e.phase === "ready" ? "Start" : over ? "Run again" : "Start over";
  $("experiment-steps").replaceChildren(...STEPS.map(([step, label]) => {
    const item = document.createElement("li");
    const done = e.done.includes(DONE[step]) || (step === "frozen" && e.done.some((d) => d === "debugger" || d === "rst"));
    item.className = done ? "done" : step === e.phase ? "now" : "";
    if (item.className === "now") item.setAttribute("aria-current", "step");
    item.textContent = (done ? "✓ " : "") + label + (step === "debugger" && done ? " (failed)" : "");
    return item;
  }));
  const text = experimentText(e, watchdog);
  if ($("experiment-text").textContent !== text) $("experiment-text").textContent = text;
}

$("experiment-start").addEventListener("click", async () => {
  $("experiment-start").disabled = true;
  try {
    const response = await fetch("/control-start", {method: "POST"});
    if (!response.ok) alert((await response.json()).error || "it can't start now");
  } finally {
    $("experiment-start").disabled = false;
    $("experiment-start").blur();             // or Space, which is STOP, would press it again
  }
});

async function pollScene() {
  let pause = 1500;
  try {
    const state = await (await fetch("/control-state")).json();
    if (!$("scene").options.length) $("scene").replaceChildren(...Object.entries(state.scenes).map(([k, v]) => new Option(v, k)));
    if (document.activeElement !== $("scene")) $("scene").value = state.scene;
    $("ai-note").textContent = state.ai;
    showExperiment(state.experiment, state.watchdog);
    if (state.experiment) pause = 400;
  } catch (e) { /* the server is gone; the badge at the top says so */ }
  setTimeout(pollScene, pause);
}
$("scene").addEventListener("change", async () => {
  $("scene").disabled = true;
  const response = await fetch("/control-scene", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({scene: $("scene").value})});
  if (!response.ok) alert((await response.json()).error || "the scene can't be changed now");
  $("scene").disabled = false;
  $("scene").blur();
});
pollScene();

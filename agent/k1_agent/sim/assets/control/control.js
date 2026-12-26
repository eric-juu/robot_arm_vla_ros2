// The simulator page's scene menu (k1_agent/sim/control_page.py). Loaded after k1_web's app.js, whose `$` it uses.
async function pollScene() {
  try {
    const state = await (await fetch("/control-state")).json();
    if (!$("scene").options.length) $("scene").replaceChildren(...Object.entries(state.scenes).map(([k, v]) => new Option(v, k)));
    if (document.activeElement !== $("scene")) $("scene").value = state.scene;
    $("ai-note").textContent = state.ai;
  } catch (e) { /* the server is gone; the badge at the top says so */ }
  setTimeout(pollScene, 1500);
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

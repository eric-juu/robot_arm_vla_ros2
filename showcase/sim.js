// The physics simulator in the browser: k1_agent/sim/physics.World, sim/sophia.SophiaLake and lab/trials.py, on MuJoCo's own
// WebAssembly build. No page code here, so that tests can run it in Node. Numbers come from demo.describe().

export function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6D2B79F5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), state | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function sample(spec, trial) {
  const draw = mulberry32(Number((BigInt(spec.seed) * 1000003n + BigInt(trial)) & 0xFFFFFFFFn));
  const u = Array.from({length: 8}, () => 2 * draw() - 1);
  const v = (name) => spec.vary[name] || 0;
  return {x: u[0] * v("position_mm") / 1000, y: u[1] * v("position_mm") / 1000, yaw: u[2] * v("angle_deg") * Math.PI / 180,
    light: 1 + u[3] * v("light"), motors: 1 + u[4] * v("motors"), friction: 1 + u[5] * v("friction"),
    stylus: [u[6] * v("stylus_mm") / 1000, u[7] * v("stylus_mm") / 1000]};
}

// A clean copy of an experiment file, or an Error saying what is wrong (trials.check, without the AIs)
export function checkSpec(spec, scenes) {
  const number = (value, low, high, what, whole) => {
    if (typeof value !== "number" || !(value >= low && value <= high) || (whole && !Number.isInteger(value))) {
      throw new Error(`${what} must be a ${whole ? "whole " : ""}number from ${low} to ${high}`);
    }
    return value;
  };
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) throw new Error("an experiment is a JSON object");
  if (![1, 2].includes(spec.version ?? 1)) throw new Error("it was made by a newer version");
  const about = Object.hasOwn(scenes, spec.scene) ? scenes[spec.scene] : null;
  if (!about) throw new Error("it has an unknown scene");
  const target = spec.target ?? about.targets[0];
  // version 2 names several models; this page runs one, and none that needs an AI
  const who = Array.isArray(spec.models) ? spec.models.find((m) => m === "taught" || m === "exact") ?? "ai" : spec.who ?? "taught";
  if (!about.targets.includes(target)) throw new Error("it has an unknown target");
  if (who === "ai") throw new Error("AI experiments only run in the Lab, on your own computer");
  if (who !== "taught" && who !== "exact") throw new Error("'who' must be taught or exact");
  const vary = {};
  for (const [k, v] of Object.entries(spec.vary ?? {})) {
    if (!Object.hasOwn(about.vary, k)) throw new Error(`unknown setting ${k}`);
    if (number(v, 0, about.vary[k], k)) vary[k] = v;
  }
  return {version: 2, name: String(spec.name || "experiment").slice(0, 80), scene: spec.scene, target, who, models: [who],
    trials: number(spec.trials ?? 20, 1, about.max_trials, "trials", true), seed: number(spec.seed ?? 1, 0, 1000000, "seed", true), vary};
}

// ---- small linear algebra ----

function solve(a, b) {          // Gaussian elimination with pivoting; a is 6 x 6
  const n = b.length, m = a.map((row, i) => [...row, b[i]]);
  for (let c = 0; c < n; c++) {
    let p = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(m[r][c]) > Math.abs(m[p][c])) p = r;
    [m[c], m[p]] = [m[p], m[c]];
    for (let r = c + 1; r < n; r++) {
      const f = m[r][c] / m[c][c];
      for (let k = c; k <= n; k++) m[r][k] -= f * m[c][k];
    }
  }
  const x = Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) {
    let sum = m[r][n];
    for (let k = r + 1; k < n; k++) sum -= m[r][k] * x[k];
    x[r] = sum / m[r][r];
  }
  return x;
}
const mod = (a, b) => ((a % b) + b) % b;

// ---- the board's behaviour: sophia.SophiaLake ----

class Board {
  constructor(world) { this.world = world; this.names = Object.keys(world.about.buttons); this.reset(); }

  reset() {
    const zero = () => Object.fromEntries(this.names.map((n) => [n, 0]));
    this.presses = zero(); this.peak = zero(); this.force = zero();
    this.bumps = 0; this.log = []; this.running = false;
    this.down = new Map(); this.lastBump = -Infinity; this.later = [];
    this.lit = new Set(["fpga_b red"]);
  }

  step() {
    const {M, model, data, about: a, wrench} = this.world, now = Object.fromEntries(this.names.map((n) => [n, 0]));
    const count = data.ncon;
    let bumped = null;
    if (count) {
      const contacts = data.contact;
      for (let i = 0; i < count; i++) {
        const c = contacts.get(i), g1 = c.geom1, g2 = c.geom2;
        c.delete();
        const name = a.plungers[g1] || a.plungers[g2];
        if (name) { M.mj_contactForce(model, data, i, wrench); now[name] += wrench.GetView()[0]; }
        else bumped = bumped || a.parts[g1] || a.parts[g2];
      }
      contacts.delete();
    }
    const time = data.time;
    if (bumped) {
      if (time - this.lastBump > a.settle) { this.bumps++; this.note(time, `bumped into ${bumped}`); }
      this.lastBump = time;
    }
    for (const name of this.names) {
      this.force[name] += (now[name] - this.force[name]) * a.timestep / a.smoothing;
      const newtons = this.force[name];
      this.peak[name] = Math.max(this.peak[name], newtons);
      if (newtons >= a.press && !this.down.has(name)) { this.presses[name]++; this.pressed(name, time); this.down.set(name, time); }
      else if (this.down.has(name)) {
        if (newtons >= a.release) this.down.set(name, time);
        else if (time - this.down.get(name) > a.settle) this.down.delete(name);
      }
    }
    while (this.later.length && this.later[0][0] <= time) this.later.shift()[1](time);
  }

  note(time, text) { this.log.push([time, text]); }
  drop(prefix) { this.lit = new Set([...this.lit].filter((l) => !l.startsWith(prefix))); }
  toggle(led) { if (!this.lit.delete(led)) this.lit.add(led); }

  pressed(name, now) {
    this.note(now, `${name} pressed`);
    if (name === "rst") {
      this.running = false;
      this.drop("soc");
      this.later = [[now + 0.5, () => { for (const l of ["soc_a red", "soc_a green", "soc_b red", "soc_b green"]) this.lit.add(l); }],
        [now + 1, (t) => { this.drop("soc"); this.lit.add("soc_a green"); this.running = true; this.note(t, "chip booted"); }]];
    } else if (name === "fpga_rst") {
      this.drop("fpga");
      this.later.push([now + 1, (t) => { this.lit.add("fpga_b red"); this.note(t, "FPGA ready"); }]);
      this.later.sort((x, y) => x[0] - y[0]);
    } else if (name === "sw8" || name === "sw9") this.toggle(name === "sw8" ? "fpga_a red" : "fpga_a green");
    else if (this.running) this.toggle({sw1: "soc_a red", sw2: "soc_a green", sw3: "soc_b red", sw4: "soc_b green"}[name]);
  }
}

// ---- physics.World ----

export class World {
  constructor(M, bytes, about) {
    this.M = M;
    this.about = about;
    const files = new M.MjVFS();
    M.FS.writeFile(`/${about.scene}.mjb`, bytes);
    this.model = M.MjModel.from_binary_path(`/${about.scene}.mjb`, files);
    M.FS.unlink(`/${about.scene}.mjb`);
    files.delete();
    this.data = new M.MjData(this.model);
    this.wrench = M.DoubleBuffer.FromArray(Array(6).fill(0));
    this.original = Object.fromEntries(about.changed.map((name) => [name, Array.from(this.model[name])]));
    this.board = about.buttons ? new Board(this) : null;
    this.change({});
    this.place(about.overview, 1);
  }

  change(c) {
    const {model, about: a, original} = this;
    for (const name of a.changed) model[name].set(original[name]);
    const {x = 0, y = 0, yaw = 0, light = 1, motors = 1, friction = 1, stylus = [0, 0]} = c;
    const [sx, sy, sz] = a.subject.xyz;
    this.moved = {xyz: [sx + x, sy + y, sz], yaw: a.subject.yaw + yaw};
    this.light = light;
    if (this.board) {
      const turn = this.moved.yaw - Math.PI / 2;
      model.body_pos.set(this.onBoard(this.moved, 0, 0, 0), 3 * a.body);
      model.body_quat.set([Math.cos(turn / 2), 0, 0, Math.sin(turn / 2)], 4 * a.body);
    } else {
      model.qpos0.set(this.moved.xyz.slice(0, 2), a.qpos);
      model.qpos0.set([Math.cos(this.moved.yaw / 2), 0, 0, Math.sin(this.moved.yaw / 2)], a.qpos + 3);
    }
    const gain = model.actuator_gainprm, bias = model.actuator_biasprm, width = gain.length / model.nu;
    for (let i = 0; i < 6; i++) { gain[i * width] *= motors; bias[i * width + 1] *= motors; }
    a.dofs.forEach((dof, i) => { model.dof_frictionloss[dof] = a.friction[i] * friction; });
    for (const g of a.stylus || []) { model.geom_pos[3 * g + 1] += stylus[0]; model.geom_pos[3 * g + 2] += stylus[1]; }
  }

  onBoard(place, x, y, height) {
    const {size, surface} = this.about, along = (y - size[1] / 2) / 1000, across = -(x - size[0] / 2) / 1000;
    const c = Math.cos(place.yaw), s = Math.sin(place.yaw), [ox, oy, oz] = place.xyz;
    return [ox + c * along - s * across, oy + s * along + c * across, oz + (surface + height) / 1000];
  }

  place(joints, gripper) {
    const {M, model, data, about: a} = this;
    M.mj_resetData(model, data);
    if (this.board) this.board.reset();
    this.gripper = gripper;
    this.finger = this.fingerGoal();
    a.q.forEach((q, i) => { data.qpos[q] = joints[i]; });
    a.fingers.forEach((q) => { data.qpos[q] = this.finger; });
    this.target = [...joints];
    M.mj_forward(model, data);
  }

  fingerGoal() { return this.about.holds_stylus ? this.about.closed : -this.about.finger_travel * (1 - this.gripper); }

  step() {
    const {M, model, data, about: a} = this, most = a.finger_speed * a.timestep, ctrl = data.ctrl;
    this.finger += Math.min(Math.max(this.fingerGoal() - this.finger, -most), most);
    for (let i = 0; i < 6; i++) ctrl[i] = this.target[i];
    ctrl[6] = ctrl[7] = this.finger;
    M.mj_step(model, data);
    if (this.board) this.board.step();
  }

  joints() { const q = this.data.qpos; return this.about.q.map((i) => q[i]); }

  // physics.aim: the joints that point the gripper straight down with its working point at `point`
  aim(point, roll = 0) {
    const {M, model, about: a} = this, data = new M.MjData(model), nv = model.nv;
    const moves = M.DoubleBuffer.FromArray(Array(3 * nv).fill(0)), turns = M.DoubleBuffer.FromArray(Array(3 * nv).fill(0));
    let error;
    try {
      a.q.forEach((q, i) => { data.qpos[q] = a.overview[i]; });
      for (let round = 0; round < 200; round++) {
        M.mj_kinematics(model, data);
        M.mj_comPos(model, data);
        const m = data.xmat.slice(9 * a.link6, 9 * a.link6 + 9), p = data.xpos.slice(3 * a.link6, 3 * a.link6 + 3);
        const axis = [m[0], m[3], m[6]], tip = axis.map((v, i) => p[i] + a.reach * v);
        error = [...point.map((v, i) => v - tip[i]), 0.3 * -axis[1], 0.3 * axis[0], 0];      // axis x (0, 0, -1)
        if (Math.max(...error.map(Math.abs)) < 1e-5) break;
        M.mj_jac(model, data, moves, turns, tip, a.link6);
        const mv = moves.GetView(), tv = turns.GetView();
        const jac = [0, 1, 2, 3, 4, 5].map((r) => a.dofs.map((dof, j) => j === 3 || j === 5 ? 0 :
          r < 3 ? mv[r * nv + dof] : 0.3 * tv[(r - 3) * nv + dof]));
        const square = jac.map((r1, i) => jac.map((r2, j) => r1.reduce((s, v, k) => s + v * r2[k], 0) + (i === j ? 1e-5 : 0)));
        const w = solve(square, error);
        a.q.forEach((q, j) => { data.qpos[q] += jac.reduce((s, row, i) => s + row[j] * w[i], 0); });
      }
      const joints = [...a.q.slice(0, 5).map((q) => data.qpos[q]), roll], [low, high] = a.limits;
      if (Math.max(...error.map(Math.abs)) > 1e-4 || joints.some((p, i) => p < low[i] || p > high[i])) throw new Error("out of reach");
      return joints;
    } finally { moves.delete(); turns.delete(); data.delete(); }
  }

  script(spec) {
    const a = this.about, place = spec.who === "exact" ? this.moved : a.subject;
    if (this.board) {
      const poses = {};
      for (const [name, height] of Object.entries(a.approach)) {
        const [x, y, z] = this.onBoard(place, ...a.buttons[spec.target], a.button_top + height), inward = 1 - a.inward / Math.hypot(x, y);
        poses[name] = this.aim([x * inward, y * inward, z]);
      }
      return new Script(a, a.overview, ["above", "near", "press", "near", "above"].map((n) => [poses[n], 0, 8]));
    }
    const [x, y] = place.xyz, turn = mod(place.yaw - Math.atan2(y, x) + Math.PI / 4, Math.PI / 2) - Math.PI / 4;
    const above = this.aim([x, y, a.pick.above], -turn), at = this.aim([x, y, a.pick.at], -turn);
    return new Script(a, a.overview, [[above, 1, 8], [at, 1, 8], [at, 0, 20], [above, 0, 14]]);
  }

  judge(spec) {
    if (this.board) {
      const pressed = Object.keys(this.board.presses).filter((n) => this.board.presses[n]);
      const wrong = pressed.filter((n) => n !== spec.target).sort();
      const outcome = wrong.length ? `pressed ${wrong.join(", ")}` : pressed.length ? "ok" : "missed";
      return {ok: outcome === "ok", outcome, bumps: this.board.bumps, force: +this.board.peak[spec.target].toFixed(1)};
    }
    const ok = this.data.xpos[3 * this.about.body + 2] > this.about.lifted;
    return {ok, outcome: ok ? "ok" : "not lifted"};
  }
}

export function stepToward(current, goal, most) {
  return current.map((t, i) => Math.abs(goal[i] - t) <= most ? goal[i] : t + Math.sign(goal[i] - t) * most);
}

export class Script {
  constructor(about, start, moves) {
    Object.assign(this, {moves, target: [...start], gripper: moves[0][1], move: 0, waited: 0, most: about.speed * about.command_period});
  }
  get done() { return this.move >= this.moves.length; }
  tick() {
    if (this.done) return;
    const [goal, gripper, wait] = this.moves[this.move];
    this.gripper = gripper;
    if (this.target.every((v, i) => v === goal[i])) { if (++this.waited >= wait) { this.move++; this.waited = 0; } }
    else this.target = stepToward(this.target, goal, this.most);
  }
}

// Sets the world up for a trial. Returns the script, or null if the arm can't reach
export function prepare(world, spec, change) {
  world.change(change);
  world.place(world.about.overview, 1);
  try { return world.script(spec); } catch { return null; }
}

export function runTick(world, script) {
  script.tick();
  world.target = script.target;
  world.gripper = script.gripper;
  for (let i = 0; i < world.about.command_steps; i++) world.step();
}

export function runTrial(world, spec, trial) {
  const change = sample(spec, trial), script = prepare(world, spec, change);
  if (!script) return {trial, change, ok: false, outcome: "out of reach"};
  while (!script.done) runTick(world, script);
  return {trial, change, ...world.judge(spec)};
}

export function likelyRange(ok, trials) {
  const z = 1.96, p = ok / trials, middle = p + z * z / (2 * trials), below = 1 + z * z / trials;
  const spread = z * Math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials));
  return [Math.max(0, (middle - spread) / below), Math.min(1, (middle + spread) / below)];
}

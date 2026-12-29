// Recordings of the arm, shown in 3D. One world is enough for all of them: it is put into a
// recording's position just before a view is drawn.
import loadMujoco from "./vendor/mujoco.js";
import {World} from "./sim.js";

let engine;
export const mujoco = () => engine ??= loadMujoco();

export async function get(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`could not load ${path} (${response.status})`);
  return response;
}

export async function openWorld(name) {
  const [M, about, packed] = await Promise.all([mujoco(), get(`models/${name}.json`).then((r) => r.json()), get(`models/${name}.mjb.gz`)]);
  const bytes = await new Response(packed.body.pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
  return new World(M, new Uint8Array(bytes), about);
}

export class Recording {
  constructor(data) {
    Object.assign(this, data);
    this.width = data.frames[0].length;
    this.count = data.frames.length;
    this.length = (this.count - 1) / this.fps;
    this.places = new Float64Array(this.width * this.count);
    const now = Array(this.width).fill(0);
    data.frames.forEach((change, i) => change.forEach((v, k) => { now[k] += v; this.places[i * this.width + k] = now[k] / this.scale; }));
    delete this.frames;
  }

  // lay the table as it was; place() also makes MuJoCo work out where a moved board is, which mj_forward alone doesn't
  prepare(world) {
    world.change(this.change);
    world.place(world.about.overview, 1);
  }

  // put the world where it was at `seconds`
  pose(world, seconds) {
    const at = Math.min(Math.max(seconds * this.fps, 0), this.count - 1), i = Math.floor(at), part = at - i, w = this.width;
    const from = i * w, to = Math.min(i + 1, this.count - 1) * w, q = world.data.qpos;
    for (let k = 0; k < w; k++) q[k] = this.places[from + k] * (1 - part) + this.places[to + k] * part;
    world.M.mj_forward(world.model, world.data);        // it also makes the blocks' rotations whole again
  }

  // the last thing that happened by then
  happened(seconds) {
    if (seconds >= this.length) return this.ok ? "The tower stands." : {"no tower": "No tower.", "only blue on green": "Only blue stands on green."}[this.outcome] || this.outcome;
    const last = this.events.filter(([t]) => t <= seconds).at(-1);
    return last ? `${last[1][0].toUpperCase()}${last[1].slice(1)}` : "Looks for the blocks";
  }
}
export const openRecording = async (name) => new Recording(await (await get(`story/${name}.json`)).json());

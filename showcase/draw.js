// Draws a MuJoCo model with three.js: the whole arm, and the wrist camera in a corner.
import * as THREE from "three";
import {OrbitControls} from "./vendor/OrbitControls.js";

export class View {
  // options: inset (the wrist camera in the top right corner: its share of the width, 0 for none), background (also the table), lines (on the table), haze (from and to which distance, m), from and at (where the camera is and looks)
  constructor(canvas, {inset = 0, background = "#ffffff", lines = "#cccccc", haze = null, from = [0.72, -0.56, 0.5], at = [0.17, 0, 0.1]} = {}) {
    this.canvas = canvas;
    this.inset = inset;
    this.background = background;
    this.lines = lines;
    this.haze = haze;
    this.renderer = new THREE.WebGLRenderer({canvas, antialias: true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    this.camera = new THREE.PerspectiveCamera(36, 4 / 3, 0.01, 20);
    this.camera.up.set(0, 0, 1);
    this.camera.position.set(...from);
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.target.set(...at);
    this.controls.minDistance = 0.12;
    this.controls.maxDistance = 2;
    this.controls.maxPolarAngle = 1.4;         // never level with the table, or under it
    this.controls.enableZoom = this.controls.enablePan = false;         // the page has to stay scrollable over the picture
    canvas.style.touchAction = "pan-y";
    this.finder = new THREE.Raycaster();
    this.wrist = new THREE.PerspectiveCamera(50, 4 / 3, 0.005, 10);
    this.wrist.matrixAutoUpdate = false;
  }

  load(world) {
    this.scene?.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); });
    const scene = this.scene = new THREE.Scene(), {model, about} = world;
    scene.background = new THREE.Color(this.background);
    if (this.haze) scene.fog = new THREE.Fog(this.background, ...this.haze);        // the table's far edge fades away
    this.ambient = new THREE.HemisphereLight(0xffffff, 0xb0b0b0, 1.7);
    this.sun = new THREE.DirectionalLight(0xffffff, 2);
    this.sun.position.set(0.05, 0.6, 1.4);
    this.sun.target.position.set(0.25, 0, 0);
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(2048, 2048);
    this.sun.shadow.radius = 3;
    this.sun.shadow.bias = -0.0005;
    Object.assign(this.sun.shadow.camera, {left: -0.6, right: 0.6, top: 0.6, bottom: -0.6, near: 0.1, far: 3});
    scene.add(this.ambient, this.sun, this.sun.target);
    this.parts = [];
    const textures = new Map(), leds = new Map(Object.entries(about.leds || {}).map(([name, id]) => [id, name]));
    this.leds = new Map();
    for (let g = 0; g < model.ngeom; g++) {
      if (model.geom_group[g] === 3) continue;                  // collision shapes
      const shape = this.shape(model, g);
      if (!shape) continue;
      const mat = model.geom_matid[g], rgba = mat >= 0 && g !== about.table ? model.mat_rgba.slice(4 * mat, 4 * mat + 4) : model.geom_rgba.slice(4 * g, 4 * g + 4);
      const material = new THREE.MeshStandardMaterial({roughness: 0.75, metalness: 0, color: new THREE.Color().setRGB(rgba[0], rgba[1], rgba[2], THREE.SRGBColorSpace)});
      if (g === about.table) { material.map = this.grid(); material.color.set("#ffffff"); }
      else if (mat >= 0) {
        const width = model.mat_texid.length / model.nmat, tex = Array.from(model.mat_texid.slice(width * mat, width * mat + width)).find((t) => t >= 0);
        if (tex !== undefined) {
          if (!textures.has(tex)) textures.set(tex, this.texture(model, tex));
          material.map = textures.get(tex);
          material.color.set("#ffffff");
        }
      }
      if (leds.has(mat)) this.leds.set(leds.get(mat), material);
      const mesh = new THREE.Mesh(shape, material);
      mesh.castShadow = g !== about.table && !material.map;
      mesh.receiveShadow = true;
      mesh.matrixAutoUpdate = false;
      scene.add(mesh);
      this.parts.push([g, mesh]);
    }
    this.subject = this.parts.filter(([g]) => model.body_rootid[model.geom_bodyid[g]] === about.body).map(([, mesh]) => mesh);
    this.outline = null;
    this.wrist.fov = model.cam_fovy[about.wrist_camera];
    this.wrist.updateProjectionMatrix();
  }

  // ---- picking things up with the mouse ----

  aimAt(event) {
    const box = this.canvas.getBoundingClientRect();
    this.finder.setFromCamera(new THREE.Vector2(2 * (event.clientX - box.left) / box.width - 1, 1 - 2 * (event.clientY - box.top) / box.height), this.camera);
  }
  // where the pointer touches the board or the block, or null
  touches(event) { this.aimAt(event); return this.finder.intersectObjects(this.subject, false)[0]?.point || null; }
  // where the pointer is at this height above the table
  at(event, height) { this.aimAt(event); return this.finder.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -height), new THREE.Vector3()); }
  // the table's direction that points right, or away, on the screen
  direction(name) {
    const across = new THREE.Vector3().setFromMatrixColumn(this.camera.matrixWorld, 0).setZ(0).normalize();
    return name === "across" ? across : new THREE.Vector3(-across.y, across.x, 0);
  }
  // a point of the world, in the canvas's pixels
  onScreen(point) {
    const p = new THREE.Vector3(...point).project(this.camera);
    return [(p.x + 1) / 2 * this.canvas.clientWidth, (1 - p.y) / 2 * this.canvas.clientHeight];
  }

  // a frame on the table: where the arm thinks the thing is
  mark(corners, wide, color) {
    const middle = corners.reduce((s, c) => [s[0] + c[0] / 4, s[1] + c[1] / 4], [0, 0]);
    const outer = corners.map(([x, y]) => [x + Math.sign(x - middle[0]) * wide, y + Math.sign(y - middle[1]) * wide]);
    const path = (points) => points.map(([x, y]) => new THREE.Vector2(x, y)), shape = new THREE.Shape(path(outer));
    shape.holes.push(new THREE.Path(path(corners)));
    this.outline = new THREE.Mesh(new THREE.ShapeGeometry(shape), new THREE.MeshBasicMaterial({color}));
    this.outline.position.z = 0.0012;
    this.scene.add(this.outline);
  }

  shape(model, g) {
    const [a, b, c] = model.geom_size.slice(3 * g, 3 * g + 3);
    switch (model.geom_type[g]) {
      case 3: return new THREE.CapsuleGeometry(a, 2 * b, 8, 20).rotateX(Math.PI / 2);
      case 5: return new THREE.CylinderGeometry(a, a, 2 * b, 28).rotateX(Math.PI / 2);
      case 6: return new THREE.BoxGeometry(2 * a, 2 * b, 2 * c);
      case 7: {
        const m = model.geom_dataid[g], first = 3 * model.mesh_vertadr[m], face = 3 * model.mesh_faceadr[m];
        const flat = new THREE.BufferGeometry();
        flat.setAttribute("position", new THREE.BufferAttribute(new Float32Array(model.mesh_vert.slice(first, first + 3 * model.mesh_vertnum[m])), 3));
        flat.setIndex(Array.from(model.mesh_face.slice(face, face + 3 * model.mesh_facenum[m])));
        const shape = flat.toNonIndexed();          // a normal for each face, so that edges stay sharp
        shape.computeVertexNormals();
        return shape;
      }
      default: return null;
    }
  }

  texture(model, t) {
    const w = model.tex_width[t], h = model.tex_height[t], start = Number(model.tex_adr[t]), from = model.tex_data.slice(start, start + 3 * w * h);
    const pixels = new Uint8Array(4 * w * h);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {       // three.js counts rows from the bottom
      const i = 3 * (y * w + x), o = 4 * ((h - 1 - y) * w + x);
      pixels[o] = from[i]; pixels[o + 1] = from[i + 1]; pixels[o + 2] = from[i + 2]; pixels[o + 3] = 255;
    }
    return this.finish(new THREE.DataTexture(pixels, w, h, THREE.RGBAFormat));
  }

  grid() {
    const canvas = document.createElement("canvas"), pen = canvas.getContext("2d");
    canvas.width = canvas.height = 128;
    pen.fillStyle = this.background; pen.fillRect(0, 0, 128, 128);
    pen.strokeStyle = this.lines; pen.lineWidth = 2; pen.strokeRect(0, 0, 128, 128);
    const texture = this.finish(new THREE.CanvasTexture(canvas));
    texture.wrapS = texture.wrapT = THREE.RepeatWrapping;
    texture.repeat.set(16, 20);
    return texture;
  }

  finish(texture) {
    Object.assign(texture, {colorSpace: THREE.SRGBColorSpace, generateMipmaps: true, minFilter: THREE.LinearMipmapLinearFilter,
      magFilter: THREE.LinearFilter, anisotropy: this.renderer.capabilities.getMaxAnisotropy(), needsUpdate: true});
    return texture;
  }

  draw(world) {
    const {data, about, board} = world, where = data.geom_xpos, turned = data.geom_xmat, c = about.wrist_camera;
    const put = (matrix, p, r, i) => matrix.set(r[9 * i], r[9 * i + 1], r[9 * i + 2], p[3 * i], r[9 * i + 3], r[9 * i + 4], r[9 * i + 5], p[3 * i + 1],
      r[9 * i + 6], r[9 * i + 7], r[9 * i + 8], p[3 * i + 2], 0, 0, 0, 1);
    for (const [g, mesh] of this.parts) { put(mesh.matrix, where, turned, g); mesh.matrixWorldNeedsUpdate = true; }
    put(this.wrist.matrix, data.cam_xpos, data.cam_xmat, c);
    this.wrist.matrixWorldNeedsUpdate = true;
    this.ambient.intensity = 1.7 * world.light;
    this.sun.intensity = 2 * world.light;
    for (const [name, material] of this.leds) {
      const on = board.lit.has(name), color = on ? about[name.split(" ")[1]] : about.off;
      material.color.setRGB(...color, THREE.SRGBColorSpace);
      material.emissive.setRGB(...(on ? color : [0, 0, 0]), THREE.SRGBColorSpace);
    }
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight, r = this.renderer;
    if (!w || !h) return;
    if (this.width !== w || this.height !== h) {
      this.width = w; this.height = h;
      r.setSize(w, h, false);
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
    }
    this.controls.update();
    r.setScissorTest(true);
    r.setViewport(0, 0, w, h); r.setScissor(0, 0, w, h);
    r.render(this.scene, this.camera);
    if (!this.inset) return;
    const iw = Math.round(w * this.inset), ih = Math.round(iw * 3 / 4), gap = 16;
    r.setViewport(w - iw - gap, h - ih - gap, iw, ih); r.setScissor(w - iw - gap, h - ih - gap, iw, ih);
    r.render(this.scene, this.wrist);
  }
}

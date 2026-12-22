// Interactive viewer for the generated hardware. Bundled to docs/viewer.js with esbuild (see docs/src/README.md).
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { toCreasedNormals } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const MM = 0.001, SCALE = 10;
const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0)).buffer;
const MATS = {
  print_main: { color: 0xeeece6, roughness: 0.5 }, print_dark: { color: 0x3c4149, roughness: 0.5 },
  accent: { color: 0xff6a1a, roughness: 0.42 }, tpu: { color: 0x17181b, roughness: 0.75 },
  servo: { color: 0x202329, roughness: 0.35 }, horn: { color: 0xc9cacd, roughness: 0.4 },
  steel: { color: 0xb9bcc3, roughness: 0.25, metalness: 1 }, brass: { color: 0xd8a24a, roughness: 0.3, metalness: 1 },
};

// exploded-view offsets in mm, in each part's own body frame
const EXPLODE = {
  gripper: [["servo", 0, -45, 0], ["shaft", 0, -45, 0], ["screw_tab", 0, 28, 0], ["horn", 0, -22, 34], ["proximal", 0, 0, 34], ["screw_mcp", 0, 30, 0],
    ["distal", 0, 0, 72], ["pad", 24, 0, 72], ["screw_pip", 0, -30, 34], ["link", 0, 26, 24], ["screw_g", 0, 16, 0], ["screw_d", 0, 44, 72], ["base", 0, 0, 0]],
  hand: [["finger", 0, 0, 62], ["pad", 26, 0, 62], ["knuckle", 0, 0, 30], ["pin_flex", 0, -14, 62], ["pin_abd", -16, 0, 30], ["rodp", 0, 4, 40], ["rodm", 0, -4, 40],
    ["horn", 0, 0, 0], ["servo", 0, 0, 0], ["shaft", 0, 0, 0], ["chassis_plate", 0, 0, -34], ["screw_plate", 0, 0, -58], ["palm", 0, 0, 0]],
};

class Model {
  constructor(name, D) {
    this.name = name; this.D = D; this.t = 0; this.ex = 0;
    this.F = new Float32Array(bytes(D.frames)); this.nb = D.bodies.length;
    this.root = new THREE.Group();
    this.bodies = D.bodies.map(() => { const g = new THREE.Group(); this.root.add(g); return g; });
    const geos = {};
    for (const [k, m] of Object.entries(D.meshes)) {
      const q = new Int16Array(bytes(m.v)), p = new Float32Array(q.length);
      for (let i = 0; i < q.length; i++) p[i] = q[i] / 100;
      let g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(p, 3));
      g.setIndex(new THREE.BufferAttribute(m.w === 2 ? new Uint16Array(bytes(m.i)) : new Uint32Array(bytes(m.i)), 1));
      geos[k] = toCreasedNormals(g, 0.5);
    }
    this.parts = D.inst.map(i => {
      const o = new THREE.Mesh(geos[i.mesh], new THREE.MeshPhysicalMaterial(MATS[D.meshes[i.mesh].mat]));
      o.castShadow = o.receiveShadow = true; o.scale.setScalar(MM);
      this.bodies[D.bodies.indexOf(i.body)].add(o);
      const e = EXPLODE[name].find(r => i.mesh.startsWith(r[0])) || ["", 0, 0, 0];
      const mirrored = name === "gripper" ? i.mesh.endsWith("_B") : i.body.startsWith("th_") || i.mesh.includes("_th");
      let v = new THREE.Vector3(e[1] * (mirrored ? -1 : 1), e[2], e[3]);
      if (name === "hand" && /^(servo|shaft)_/.test(i.mesh)) v.set((i.mesh.endsWith("p") ? 46 : -46) * (mirrored ? -1 : 1), 0, 0);
      return { o, v };
    });
    this.pose(0);
    // palm frame to world: undo the simulator's palm-down mounting, stand the model on its base plate
    const inv = new THREE.Matrix4();
    if (name === "hand") {
      const g = this.bodies[D.bodies.indexOf("palm")]; g.updateMatrix(); inv.copy(g.matrix).invert();
      const [cx, cy] = D.meta.center_mm;
      inv.premultiply(new THREE.Matrix4().makeTranslation(-cx * MM, -cy * MM, -D.meta.plate_z_mm * MM));
    } else inv.makeTranslation(0, 0, -D.meta.base_z_mm * MM);
    const up = new THREE.Matrix4().makeRotationX(-Math.PI / 2);
    this.root.matrixAutoUpdate = false;
    this.root.matrix.copy(new THREE.Matrix4().makeScale(SCALE, SCALE, SCALE).multiply(up).multiply(inv));
  }
  pose(t) {
    const n = this.D.n, i = Math.min(Math.floor(t), n - 2), x = t - i, F = this.F, qa = new THREE.Quaternion(), qb = new THREE.Quaternion();
    for (let b = 0; b < this.nb; b++) {
      const p = (i * this.nb + b) * 7, r = p + this.nb * 7, g = this.bodies[b];
      g.position.set(F[p] + (F[r] - F[p]) * x, F[p + 1] + (F[r + 1] - F[p + 1]) * x, F[p + 2] + (F[r + 2] - F[p + 2]) * x);
      qa.set(F[p + 4], F[p + 5], F[p + 6], F[p + 3]); qb.set(F[r + 4], F[r + 5], F[r + 6], F[r + 3]);
      g.quaternion.copy(qa.slerp(qb, x));
    }
  }
  explode(u) { for (const { o, v } of this.parts) o.position.copy(v).multiplyScalar(u * MM); }
}

function start(el) {
  const canvas = el.querySelector("canvas");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 0.95;
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFShadowMap;
  const scene = new THREE.Scene();
  scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
  scene.environmentIntensity = 0.42;
  const key = new THREE.DirectionalLight(0xfff1e0, 2.6); key.position.set(-3, 5, 3); key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048); key.shadow.radius = 6; key.shadow.bias = -0.0004; key.shadow.normalBias = 0.01;
  Object.assign(key.shadow.camera, { left: -2, right: 2, top: 2, bottom: -2, near: 1, far: 12 });
  const rim = new THREE.DirectionalLight(0xc4dcff, 1.3); rim.position.set(3, 3, -4);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(20, 20), new THREE.ShadowMaterial({ opacity: 0.45 }));
  floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true;
  scene.add(key, rim, floor);
  const cam = new THREE.PerspectiveCamera(28, 1, 0.1, 50);
  const ctl = new OrbitControls(cam, canvas);
  Object.assign(ctl, { enableDamping: true, enablePan: false, enableZoom: false, autoRotate: !matchMedia("(prefers-reduced-motion: reduce)").matches, autoRotateSpeed: 0.9, maxPolarAngle: 1.52 });
  ctl.addEventListener("start", () => { ctl.autoRotate = false; });

  const models = {}, ui = n => el.querySelector(`[data-ui=${n}]`);
  let cur = null, exT = 0;
  const pick = name => {
    if (cur) scene.remove(cur.root);
    cur = models[name] ||= new Model(name, window.P2H[name]);
    scene.add(cur.root);
    const hand = name === "hand";
    ctl.target.set(0, hand ? 0.52 : 0.42, 0);
    cam.position.set(hand ? -2.6 : 1.7, hand ? 1.9 : 1.4, hand ? 4.3 : 3.3);
    ui("motion").value = 0; ui("motionLabel").textContent = hand ? "Simulated motion" : "Close the fingers";
    el.querySelectorAll("[data-model]").forEach(b => b.setAttribute("aria-pressed", b.dataset.model === name));
    apply();
  };
  const apply = () => {
    const u = +ui("motion").value / 1000;
    cur.pose(u * (cur.D.n - 1) * 0.99999);
    ui("motionOut").textContent = cur.name === "hand" ? `${(u * (cur.D.n - 1) / 30).toFixed(1)} s` : `${Math.round(u * cur.D.meta.limit)}°`;
  };
  // one slider at a time: exploding a closed hand would push parts through each other
  ui("motion").addEventListener("input", () => { ui("explode").value = 0; apply(); });
  ui("explode").addEventListener("input", () => { ui("motion").value = 0; apply(); });
  el.querySelectorAll("[data-model]").forEach(b => b.addEventListener("click", () => pick(b.dataset.model)));
  const size = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setSize(w, h, false); cam.aspect = w / h;
    cam.fov = 2 * Math.atan(Math.tan(14 * Math.PI / 180) * Math.max(1, 1.45 / cam.aspect)) * 180 / Math.PI;   // keep the width in view on phones
    cam.updateProjectionMatrix();
  };
  new ResizeObserver(size).observe(canvas); size();
  let on = true; new IntersectionObserver(e => { on = e[0].isIntersecting; }).observe(canvas);
  pick("gripper");
  renderer.setAnimationLoop(() => {
    if (!on) return;
    const goal = +ui("explode").value / 1000; exT += (goal - exT) * 0.14; cur.explode(exT);
    ctl.update(); renderer.render(scene, cam);
  });
}
start(document.getElementById("viewer"));

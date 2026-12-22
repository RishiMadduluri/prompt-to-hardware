// Interactive viewer for the generated hardware. Bundled to docs/viewer.js with esbuild (see docs/src/README.md).
//
// Image quality comes from averaging many renders: each one nudges the camera inside a pixel and a lens, moves the key
// light over its softbox, and lights the scene from one random part of the sky. The average has true soft shadows,
// contact shading, blurred floor reflections, depth of field and clean edges. A still view keeps refining to 320 samples.
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { FullScreenQuad } from "three/examples/jsm/postprocessing/Pass.js";
import { toCreasedNormals } from "three/examples/jsm/utils/BufferGeometryUtils.js";

const MM = 0.001, SCALE = 10, STILL = 320, BG = new THREE.Color(0x1f2329);
const P2H = window.P2H, CALM = matchMedia("(prefers-reduced-motion: reduce)").matches;
const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0)).buffer;
const ease = x => x * x * (3 - 2 * x), clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const halton = (i, b) => { let f = 1, r = 0; for (; i > 0; i = Math.floor(i / b)) { f /= b; r += f * (i % b); } return r; };

const MATS = {
  print_main: { color: 0xe4e1d8, roughness: 0.46, layers: 1 }, print_dark: { color: 0x2f333b, roughness: 0.46, layers: 1 },
  accent: { color: 0xff5a0c, roughness: 0.4, layers: 1 }, tpu: { color: 0x0e0f11, roughness: 0.7 },
  servo: { color: 0x1b1e23, roughness: 0.34, clearcoat: 0.35, clearcoatRoughness: 0.3 }, horn: { color: 0xd4d5d8, roughness: 0.38 },
  steel: { color: 0xb4b7be, roughness: 0.24, metalness: 1 }, brass: { color: 0xd39a3e, roughness: 0.27, metalness: 1 },
  object: { color: 0x0b54d8, roughness: 0.36, clearcoat: 0.5, clearcoatRoughness: 0.24 },
};
const NAMES = [   // mesh prefix, label, what it is, key in the printed-mass table
  ["base", "Palm", "printed, PLA", "base"], ["proximal", "Lower finger", "printed, PLA", "proximal"], ["distal", "Fingertip", "printed, PLA", "distal"],
  ["link", "Linkage bar", "printed, PLA", "link"], ["pad", "Grip pad", "printed, soft TPU", "pad_tpu"], ["finger", "Finger", "printed, PLA", "finger"],
  ["knuckle", "Knuckle", "printed, PLA", "knuckle"], ["palm_fingers", "Finger-side palm", "printed, PLA", "palm_fingers"], ["palm_thumb", "Thumb-side palm", "printed, PLA", "palm_thumb"],
  ["chassis_plate", "Chassis plate", "printed, PLA", "chassis_plate"], ["servo", "Servo", "bought"], ["shaft", "Servo shaft", "part of the servo"],
  ["horn", "Servo horn", "comes with the servo"], ["rod", "Pushrod", "2 mm steel"], ["pin", "Hinge pin", "steel"], ["screw", "Screw", "M2 steel"],
];

// exploded-view offsets in mm, in each part's own body frame
const EXPLODE = {
  gripper: [["servo", 0, -45, 0], ["shaft", 0, -45, 0], ["screw_tab", 0, 28, 0], ["horn", 0, -22, 34], ["proximal", 0, 0, 34], ["screw_mcp", 0, 30, 0],
    ["distal", 0, 0, 72], ["pad", 24, 0, 72], ["screw_pip", 0, -30, 34], ["link", 0, 26, 24], ["screw_g", 0, 16, 0], ["screw_d", 0, 44, 72], ["base", 0, 0, 0]],
  hand: [["finger", 0, 0, 62], ["pad", 26, 0, 62], ["knuckle", 0, 0, 30], ["pin_flex", 0, -14, 62], ["pin_abd", -16, 0, 30], ["rodp", 0, 4, 40], ["rodm", 0, -4, 40],
    ["horn", 0, 0, 0], ["servo", 0, 0, 0], ["shaft", 0, 0, 0], ["chassis_plate", 0, 0, -34], ["screw_plate", 0, 0, -58], ["palm", 0, 0, 0]],
};
const PHASES = { gripper: [[0, "Lower"], [0.5, "Close"], [2, "Lift"], [3, "Hold"], [4, "Shake"], [5, "Release"]],
  hand: [[0, "Lower"], [0.6, "Close"], [1.6, "Lift"], [2.4, "Hold"], [3.4, "Shake"], [4.4, "Release"]] };

// ------------------------------------------------------------------ materials
function material(kind) {
  const { layers, ...p } = MATS[kind];
  const m = new THREE.MeshPhysicalMaterial(p);
  m.onBeforeCompile = s => {
    // The sampled sky light supplies the diffuse ambient with real occlusion, so the environment map keeps only a little of it.
    s.fragmentShader = s.fragmentShader.replace("#include <lights_fragment_maps>", "#include <lights_fragment_maps>\n irradiance *= 0.22;");
    if (layers) {   // 0.2 mm print layers, visible close up and faded out before they could shimmer
      s.vertexShader = s.vertexShader.replace("#include <common>", "#include <common>\n varying vec3 vMm;")
        .replace("#include <begin_vertex>", "#include <begin_vertex>\n vMm = position;");
      s.fragmentShader = s.fragmentShader.replace("#include <common>", "#include <common>\n varying vec3 vMm; uniform mat3 normalMatrix;")
        .replace("#include <normal_fragment_maps>", `#include <normal_fragment_maps>
          { float w = fwidth(vMm.y) / 0.2; vec3 ax = normalize(normalMatrix * vec3(0., 1., 0.));
            float side = 1. - abs(dot(normal, ax));
            normal = normalize(normal + ax * sin(vMm.y * 31.4159) * 0.2 * side * (1. - smoothstep(0.22, 0.6, w))); }`);
    }
  };
  m.customProgramCacheKey = () => (layers ? "layers" : "plain");
  return m;
}

const geoCache = {};
function geometry(key) {
  if (geoCache[key]) return geoCache[key];
  const m = P2H.geo[key], q = new Uint16Array(bytes(m.v)), p = new Float32Array(q.length);
  for (let i = 0; i < q.length; i++) p[i] = q[i] / 100;
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.BufferAttribute(p, 3));
  g.setIndex(new THREE.BufferAttribute(m.w === 2 ? new Uint16Array(bytes(m.i)) : new Uint32Array(bytes(m.i)), 1));
  return geoCache[key] = toCreasedNormals(g, 0.5);
}

function objectGeometry(o) {
  const r = o.d * MM / 2;
  if (o.type === "sphere") return new THREE.SphereGeometry(r, 96, 64);
  const b = 0.0012, h = o.h * MM;
  if (o.type === "cylinder") {
    const pts = [[0, -h / 2]];
    for (let k = 0; k <= 6; k++) { const a = k * Math.PI / 12; pts.push([r - b + b * Math.sin(a), -h / 2 + b - b * Math.cos(a)]); }
    for (let k = 0; k <= 6; k++) { const a = k * Math.PI / 12; pts.push([r - b + b * Math.cos(a), h / 2 - b + b * Math.sin(a)]); }
    pts.push([0, h / 2]);
    return new THREE.LatheGeometry(pts.map(p => new THREE.Vector2(...p)), 128).rotateX(Math.PI / 2);
  }
  const s = new THREE.Shape(), q = r - b;
  s.moveTo(-q, -q); s.lineTo(q, -q); s.lineTo(q, q); s.lineTo(-q, q); s.closePath();
  return new THREE.ExtrudeGeometry(s, { depth: h - 2 * b, bevelEnabled: true, bevelSize: b, bevelThickness: b, bevelSegments: 5 }).translate(0, 0, -h / 2 + b);
}

// ------------------------------------------------------------------ one design
class Model {
  constructor(kind, D) {
    this.kind = kind; this.D = D; this.nb = D.bodies.length;
    this.F = new Int16Array(bytes(D.frames)); this.T = D.trials.map(t => new Int16Array(bytes(t.frames)));
    this.root = new THREE.Group(); this.root.matrixAutoUpdate = false;
    this.bodies = [...D.bodies, "object"].map(() => { const g = new THREE.Group(); this.root.add(g); return g; });
    this.parts = D.inst.map(i => {
      const M = D.meshes[i.mesh], o = new THREE.Mesh(geometry(M.g), material(M.mat));
      o.castShadow = o.receiveShadow = true; o.scale.setScalar(MM);
      this.bodies[D.bodies.indexOf(i.body)].add(o);
      const e = EXPLODE[kind].find(r => i.mesh.startsWith(r[0])) || ["", 0, 0, 0];
      const mirrored = kind === "gripper" ? i.mesh.endsWith("_B") : i.body.startsWith("th_") || i.mesh.includes("_th");
      const v = new THREE.Vector3(e[1] * (mirrored ? -1 : 1), e[2], e[3]);
      if (kind === "hand" && /^(servo|shaft)_/.test(i.mesh)) v.set((i.mesh.endsWith("p") ? 46 : -46) * (mirrored ? -1 : 1), 0, 0);
      const n = NAMES.filter(r => i.mesh.startsWith(r[0])).sort((a, b) => b[0].length - a[0].length)[0] || ["", i.mesh, ""];
      const g = n[3] && D.mass[n[3]];
      o.userData = { label: n[1] === "Servo" ? `${D.servo} servo` : n[1], note: n[2] + (g ? `, about ${g < 1 ? g.toFixed(1) : Math.round(g)} g` : "") };
      return { o, v, home: new THREE.Vector3(...M.o) };
    });
    this.things = D.trials.map(t => {
      const o = new THREE.Mesh(objectGeometry(t.object), material("object"));
      o.castShadow = o.receiveShadow = true; o.visible = false;
      const x = t.object, shape = x.type === "sphere" ? "ball" : x.type === "box" ? "box" : "cylinder";
      o.userData = { label: `${Math.round(x.d)} mm ${shape}`, note: `${Math.round(x.mass_g)} g test object` };
      this.bodies[this.nb].add(o); return o;
    });
    this.pose(this.F, D.n, this.nb, 0); this.explode(0);
    // display stand: undo the simulator's palm-down mounting and put the model on its base plate
    const inv = new THREE.Matrix4(), S = new THREE.Matrix4().makeScale(SCALE, SCALE, SCALE).multiply(new THREE.Matrix4().makeRotationX(-Math.PI / 2));
    if (kind === "hand") {
      const g = this.bodies[D.bodies.indexOf("palm")]; g.updateMatrix(); inv.copy(g.matrix).invert();
      const [cx, cy] = D.meta.center_mm;
      inv.premultiply(new THREE.Matrix4().makeTranslation(-cx * MM, -cy * MM, (2.1 - D.meta.plate_z_mm) * MM));   // stands on its screw heads
    } else {
      const b = this.parts.find(p => p.o.userData.label === "Palm").o;
      b.geometry.computeBoundingBox(); inv.makeTranslation(0, 0, -b.position.z - b.parent.position.z - b.geometry.boundingBox.min.z * MM);
    }
    this.stand = S.clone().multiply(new THREE.Matrix4().makeRotationZ(kind === "hand" ? 0 : Math.PI)).multiply(inv);   // linkage side to the front
    this.table = S.clone().multiply(new THREE.Matrix4().makeTranslation(kind === "hand" ? -D.meta.S_h / 2 * MM : 0, 0, 0));   // simulator world, table at 0
    this.place(false);
  }
  place(onTable) { this.root.matrix.copy(onTable ? this.table : this.stand); this.root.matrixWorldNeedsUpdate = true; }
  pose(F, n, nb, t) {
    const i = clamp(Math.floor(t), 0, Math.max(0, n - 2)), x = n > 1 ? t - i : 0, qa = new THREE.Quaternion(), qb = new THREE.Quaternion();
    for (let b = 0; b < nb; b++) {
      const p = (i * nb + b) * 7, r = n > 1 ? p + nb * 7 : p, g = this.bodies[b], L = k => (F[p + k] + (F[r + k] - F[p + k]) * x) / 1e5;
      g.position.set(L(0), L(1), L(2));
      qa.set(F[p + 4], F[p + 5], F[p + 6], F[p + 3]).normalize(); qb.set(F[r + 4], F[r + 5], F[r + 6], F[r + 3]).normalize();
      g.quaternion.copy(qa.slerp(qb, x));
    }
  }
  motion(u) { this.pose(this.F, this.D.n, this.nb, u * (this.D.n - 1)); }
  trial(k, u) { this.pose(this.T[k], this.D.trials[k].n, this.nb + 1, u * (this.D.trials[k].n - 1)); }
  explode(u) { for (const { o, v, home } of this.parts) o.position.copy(v).multiplyScalar(u).add(home).multiplyScalar(MM); }
  focus(part) {
    for (const o of [...this.parts.map(p => p.o), ...this.things]) {
      const ghost = part && o !== part;
      if (o.material.transparent !== !!ghost) o.material.needsUpdate = true;     // opaque and see-through use different shaders
      o.material.transparent = !!ghost; o.material.opacity = ghost ? 0.09 : 1; o.material.depthWrite = !ghost; o.castShadow = !ghost;
    }
  }
}

// ------------------------------------------------------------------ studio and averaging renderer
function environment(renderer) {
  const s = new THREE.Scene(); s.background = new THREE.Color(0x0b0c0f);
  const panel = (w, h, pos, color, power) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(power), side: THREE.DoubleSide }));
    m.position.set(...pos); m.lookAt(0, 0, 0); s.add(m);
  };
  panel(5, 5, [-4, 6, 3], 0xfff0de, 7); panel(1.2, 7, [6, 2.5, -2.5], 0xffc79a, 9); panel(1.2, 7, [-5.5, 2.5, -4], 0xb9d6ff, 8);
  panel(6, 1.4, [2.5, 3, 6.5], 0xdfe9ff, 2.6); panel(14, 14, [0, -5, 0], 0x3a3f48, 0.5);
  const p = new THREE.PMREMGenerator(renderer), t = p.fromScene(s, 0.02).texture; p.dispose();
  return t;
}

class Studio {
  constructor(canvas) {
    const r = this.r = new THREE.WebGLRenderer({ canvas, antialias: false, powerPreference: "high-performance" });
    r.toneMapping = THREE.AgXToneMapping; r.toneMappingExposure = 1.75; r.autoClear = true;
    r.shadowMap.enabled = true; r.shadowMap.type = THREE.PCFShadowMap; r.shadowMap.autoUpdate = false;
    const type = r.extensions.has("EXT_color_buffer_float") ? THREE.FloatType : THREE.HalfFloatType;
    const rt = (t, depth) => new THREE.WebGLRenderTarget(4, 4, { type: t, depthBuffer: depth, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter });
    this.sample = rt(THREE.HalfFloatType, true); this.mirror = rt(THREE.HalfFloatType, true);
    this.sum = [0, 1].map(() => { const t = rt(type, false); t.texture.minFilter = t.texture.magFilter = THREE.NearestFilter; return t; });
    const scene = this.scene = new THREE.Scene();
    scene.environment = environment(r); scene.environmentIntensity = 0.85;
    const light = (color, power, map, radius) => {
      const l = new THREE.DirectionalLight(color, power); l.castShadow = true; l.shadow.mapSize.set(map, map);
      Object.assign(l.shadow, { bias: -0.0003, normalBias: 0.006, radius });
      Object.assign(l.shadow.camera, { left: -1.9, right: 1.9, top: 1.9, bottom: -1.9, near: 1, far: 12 });
      scene.add(l, l.target); return l;
    };
    this.key = light(0xfff0dd, 3.3, 2048, 2.5); this.sky = light(0xdbe7ff, 1.9, 1024, 3);
    this.rim = new THREE.DirectionalLight(0xbfd8ff, 0.8); this.rim.position.set(3.4, 2.6, -4); scene.add(this.rim);
    this.floor = this.makeFloor(); scene.add(this.floor);
    this.cam = new THREE.PerspectiveCamera(26, 1, 0.1, 60); this.eye = this.cam.clone(); this.under = this.cam.clone();
    this.target = new THREE.Vector3(); this.n = 0; this.k = 3; this.scale = 1;
    const quad = (uniforms, fragmentShader, toneMapped) => new FullScreenQuad(new THREE.ShaderMaterial({
      uniforms, toneMapped, depthTest: false, depthWrite: false, vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0., 1.); }", fragmentShader }));
    this.mix = quad({ a: { value: null }, b: { value: null }, w: { value: 1 } },
      "uniform sampler2D a, b; uniform float w; varying vec2 vUv; void main(){ vec4 s = min(texture2D(b, vUv), vec4(12.)); gl_FragColor = w >= 1. ? s : mix(texture2D(a, vUv), s, w); }", false);
    this.out = quad({ a: { value: null } }, `uniform sampler2D a; varying vec2 vUv;
      float h(vec2 p){ return fract(52.9829189 * fract(dot(p, vec2(.06711056, .00583715)))); }
      void main(){ vec3 c = texture2D(a, vUv).rgb; vec2 q = vUv - .5; c *= 1. - .55 * dot(q, q);
        gl_FragColor = vec4(c, 1.);
        #include <tonemapping_fragment>
        gl_FragColor.rgb = mix(vec3(dot(gl_FragColor.rgb, vec3(.2126, .7152, .0722))), gl_FragColor.rgb, 1.34);
        gl_FragColor.rgb = pow(max(gl_FragColor.rgb, 0.), vec3(1.1));
        #include <colorspace_fragment>
        gl_FragColor.rgb += (h(gl_FragCoord.xy) - .5) / 255.; }`, true);
  }
  makeFloor() {
    this.fu = { tMirror: { value: this.mirror.texture }, uTM: { value: new THREE.Matrix4() }, uBg: { value: BG } };
    const m = new THREE.MeshStandardMaterial({ color: 0x1c1f25, roughness: 0.6 });
    m.onBeforeCompile = s => {
      Object.assign(s.uniforms, this.fu);
      s.vertexShader = s.vertexShader.replace("#include <common>", "#include <common>\n uniform mat4 uTM; varying vec4 vM; varying vec3 vW;")
        .replace("#include <begin_vertex>", "#include <begin_vertex>\n vW = (modelMatrix * vec4(transformed, 1.)).xyz; vM = uTM * vec4(vW, 1.);");
      s.fragmentShader = s.fragmentShader.replace("#include <common>", "#include <common>\n uniform sampler2D tMirror; uniform vec3 uBg; varying vec4 vM; varying vec3 vW;")
        .replace("#include <lights_fragment_maps>", "#include <lights_fragment_maps>\n irradiance *= 0.1; radiance *= 0.12;")
        .replace("#include <lights_fragment_end>", "#include <lights_fragment_end>\n reflectedLight.directSpecular *= 0.12;")
        .replace("#include <opaque_fragment>", `
          { vec4 rc = texture2DProj(tMirror, vM); float g = pow(1. - abs(dot(normalize(vViewPosition), normal)), 3.);
            float f = mix(.07, .42, g); outgoingLight = outgoingLight * (1. - rc.a * f * .6) + rc.rgb * f;
            outgoingLight = mix(outgoingLight, uBg, smoothstep(0.6, 8., length(vW.xz))); }
          #include <opaque_fragment>`);
    };
    const f = new THREE.Mesh(new THREE.PlaneGeometry(80, 80), m); f.rotation.x = -Math.PI / 2; f.receiveShadow = true;
    return f;
  }
  size(w, h) {
    const d = Math.min(devicePixelRatio, 2) * this.scale; this.r.setPixelRatio(d); this.r.setSize(w, h, false);
    const W = Math.round(w * d), H = Math.round(h * d);
    for (const t of [this.sample, ...this.sum]) t.setSize(W, H);
    this.mirror.setSize(W >> 1, H >> 1); this.W = W; this.H = H; this.n = 0;
  }
  /** One sample of the image, added to the running average. */
  one(moving) {
    const i = this.n + 1, { r, cam, eye, under, target } = this, U = [2, 3, 5, 7, 11, 13, 17, 19].map(b => halton(i, b));
    // key light somewhere on its softbox
    const a = U[2] * 2 * Math.PI, q = Math.sqrt(U[3]) * 1.0;
    this.key.target.position.copy(target).setY(0.6); this.key.position.set(-3 + q * Math.cos(a), 5, 3 + q * Math.sin(a)).add(this.key.target.position);
    // one direction of the sky, chosen in proportion to what it adds to an upward surface
    const b = U[4] * 2 * Math.PI, e = Math.sqrt(U[5]) * 0.97, y = Math.sqrt(1 - e * e);
    this.sky.target.position.copy(this.key.target.position); this.sky.position.set(e * Math.cos(b), y, e * Math.sin(b)).multiplyScalar(6).add(this.sky.target.position);
    // eye: a point on the lens, a point in the pixel
    eye.copy(cam); const lens = moving ? 0 : 0.012 * Math.sqrt(U[6]), la = U[7] * 2 * Math.PI;
    eye.position.addScaledVector(new THREE.Vector3(1, 0, 0).applyQuaternion(cam.quaternion), lens * Math.cos(la))
      .addScaledVector(new THREE.Vector3(0, 1, 0).applyQuaternion(cam.quaternion), lens * Math.sin(la));
    eye.lookAt(target); eye.setViewOffset(this.W, this.H, U[0] - 0.5, U[1] - 0.5, this.W, this.H); eye.updateMatrixWorld();
    // the camera seen in a slightly rough floor: tilting the mirror blurs reflections more the higher the part is
    const tilt = moving ? 0.03 : 0.08, N = new THREE.Vector3((U[4] - 0.5) * tilt, 1, (U[6] - 0.5) * tilt).normalize(), flip = v => v.addScaledVector(N, -2 * N.dot(v));
    under.copy(cam); under.position.copy(flip(cam.position.clone())); under.up.copy(flip(new THREE.Vector3(0, 1, 0).applyQuaternion(cam.quaternion)));
    under.lookAt(flip(target.clone())); under.updateMatrixWorld(); under.projectionMatrix.copy(cam.projectionMatrix);
    this.fu.uTM.value.set(0.5, 0, 0, 0.5, 0, 0.5, 0, 0.5, 0, 0, 0.5, 0.5, 0, 0, 0, 1).multiply(under.projectionMatrix).multiply(under.matrixWorldInverse);
    const soft = moving ? 2 + 9 / this.k : 2.5; this.key.shadow.radius = soft; this.sky.shadow.radius = moving ? soft * 1.6 : 3;   // few samples need more blur each
    r.shadowMap.needsUpdate = true;
    this.floor.visible = false; r.setClearColor(0, 0); r.setRenderTarget(this.mirror); r.render(this.scene, under);
    this.floor.visible = true; r.setClearColor(BG, 1); r.setRenderTarget(this.sample); r.render(this.scene, eye);
    const m = this.mix.material.uniforms; m.a.value = this.sum[0].texture; m.b.value = this.sample.texture; m.w.value = 1 / i;
    r.setRenderTarget(this.sum[1]); this.mix.render(r); this.sum.reverse(); this.n = i;
  }
  frame(moving) {
    if (moving) this.n = 0;
    if (this.n >= STILL) return;
    for (let k = 0; k < this.k; k++) this.one(moving);
    this.out.material.uniforms.a.value = this.sum[0].texture; this.r.setRenderTarget(null); this.out.render(this.r);
  }
  /** Spend whatever time the machine has: more samples per frame when fast, fewer (then fewer pixels) when slow. */
  pace(dt) {
    if (dt > 400) { this.wait = 0; return false; }      // a hidden tab, not a slow machine
    this.avg = this.avg ? this.avg * 0.85 + dt * 0.15 : dt;
    if ((this.wait = (this.wait || 0) + 1) < 14) return false;
    this.wait = 0;
    if (this.avg < 19 && this.k < 8) this.k++;
    else if (this.avg > 27 && this.k > 1) this.k--;
    else if (this.avg > 42 && this.scale > 0.5) { this.scale *= 0.8; return true; }
    return false;
  }
}

// ------------------------------------------------------------------ page
const script = src => new Promise((ok, no) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = no; document.head.append(s); });

function start(el) {
  const $ = n => el.querySelector(`[data-ui=${n}]`), canvas = el.querySelector("canvas"), st = new Studio(canvas), { cam } = st;
  const ctl = new OrbitControls(cam, canvas);
  Object.assign(ctl, { enableDamping: true, dampingFactor: 0.07, enablePan: false, enableZoom: false, minDistance: 1.6, maxDistance: 14, maxPolarAngle: 1.53, rotateSpeed: 0.8 });
  const models = {}, S = { tab: "gripper", mode: "look", cur: null, key: "g100_d055", k: 0, u: 0, play: false, spin: !CALM, ex: 0, move: null, dirty: 3, hover: null, focus: null };
  window.p2hViewer = { S, st, cam, ctl };

  const VIEW = { gripper: { look: [0, 0.44, 0, 1.75, 0.95, 3.35], grasp: [0, 0.84, 0, -1.8, 0.62, 4.6], ex: 1.42 }, hand: { look: [0, 0.6, 0, -2.25, 1.2, 3.9], grasp: [0, 0.85, 0, 2.3, 0.75, 4.9], ex: 1.3 } };
  const goTo = (ms = 1100) => {
    const v = VIEW[S.cur.kind], [x, y, z, dx, dy, dz] = v[S.mode === "grasp" ? "grasp" : "look"], far = S.mode === "explode" ? v.ex : 1;
    const wide = S.cur.D.meta.S && S.cur.kind === "gripper" ? clamp(S.cur.D.meta.S / 84, 0.85, 1.45) : 1;
    const T = new THREE.Vector3(x, S.mode === "explode" ? y * 1.35 : y, z), P = new THREE.Vector3(dx, dy, dz).multiplyScalar(far * wide).add(T);
    S.move = { t: 0, ms: CALM ? 1 : ms, p0: cam.position.clone(), t0: ctl.target.clone(), P, T };
  };
  const setPart = p => { S.focus = p; S.cur.focus(p); S.dirty = 2; };
  const ui = () => {
    el.querySelectorAll("[data-tab]").forEach(b => b.setAttribute("aria-pressed", b.dataset.tab === S.tab));
    el.querySelectorAll("[data-mode]").forEach(b => { b.setAttribute("aria-pressed", b.dataset.mode === S.mode); b.hidden = S.tab === "grid" && b.dataset.mode === "move"; });
    const D = S.cur.D, g = S.mode === "grasp";
    $("row").hidden = S.mode === "look"; $("play").hidden = !(g || S.mode === "move"); $("play").textContent = S.play ? "Pause" : "Play";
    $("objects").hidden = !g || D.trials.length < 2; $("grid").hidden = S.tab !== "grid"; el.classList.toggle("short", S.tab === "grid");
    if (g && $("objects").dataset.of !== S.tab) {
      $("objects").dataset.of = S.tab; $("objects").replaceChildren(...D.trials.map((t, k) => {
        const b = document.createElement("button"); b.textContent = S.cur.things[k].userData.label; b.dataset.k = k;
        b.onclick = () => { S.k = k; S.u = 0; S.play = true; ui(); }; return b;
      }));
    }
    $("objects").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", +b.dataset.k === S.k));
    S.cur.things.forEach((o, k) => { o.visible = g && k === S.k; });
    const note = $("note");
    if (S.tab === "grid") {
      const c = P2H.grid[S.key];
      note.textContent = `${c.g} g, up to ${c.mm} mm: ${c.servo} servos at ${c.v} V, ${c.L} mm fingers${c.pads ? ", soft pads" : ""}, $${c.usd.toFixed(2)}. Holds ${c.of} of ${c.of} test objects; ${c.shook} ${c.shook === 1 ? "survives" : "survive"} every shake.`;
      $("grid").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", b.dataset.key === S.key));
    } else note.textContent = g ? "A graded trial, replayed from the physics simulator at real speed." : S.mode === "move" ? (S.tab === "hand" ? "Hand motion recorded in the physics simulator." : "One servo per finger. The linkage curls the tip.") : S.mode === "explode" ? "Every part you would print or buy." : "Drag to turn. Click a part to single it out.";
    S.dirty = 3;
  };
  const mode = m => {
    S.mode = m; S.u = 0; S.play = (m === "grasp" || m === "move") && !CALM; S.spin = m === "look" && S.spin; setPart(null);
    S.cur.place(m === "grasp"); if (m !== "grasp" && m !== "move") S.cur.motion(0);
    S.goal = m === "explode" ? 1 : 0; goTo(); ui();
  };
  const show = (m, md) => {
    if (S.cur) { st.scene.remove(S.cur.root); setPart(null); }
    S.cur = m; S.k = 0; S.ex = 0; m.explode(0); st.scene.add(m.root); mode(md);
  };
  const design = async key => {
    S.key = key; const c = P2H.grid[key]; el.classList.add("busy");
    try {
      P2H.loaded ||= {};
      await Promise.all([...c.files, key].map(f => P2H.loaded[f] ||= script(`designs/${f}.js`)));
      if (S.tab === "grid" && S.key === key) show(models[key] ||= new Model("gripper", P2H.designs[key]), S.mode === "explode" ? "explode" : "grasp");
    } catch { $("note").textContent = "This design could not be loaded."; }
    el.classList.remove("busy");
  };
  const tab = t => {
    S.tab = t; S.spin = false; $("objects").dataset.of = "";
    if (t === "grid") design(S.key); else show(models[t] ||= new Model(t, P2H[t]), S.mode);
  };

  // grid of designs: load down, size across
  const keys = Object.keys(P2H.grid), G = [...new Set(keys.map(k => P2H.grid[k].g))], W = [...new Set(keys.map(k => P2H.grid[k].mm))];
  const cell = (tag, text, cls) => { const e = document.createElement(tag); e.textContent = text; if (cls) e.className = cls; return e; };
  $("grid").append(cell("span", "", ""), ...W.map(w => cell("span", `${w}`, "h")), ...G.flatMap(g => [cell("span", `${g} g`, "v"), ...W.map(w => {
    const k = keys.find(q => P2H.grid[q].g === g && P2H.grid[q].mm === w), c = P2H.grid[k], b = cell("button", `${c.shook}/${c.of}`);
    b.dataset.key = k; b.className = c.shook === c.of ? "full" : c.shook >= 4 ? "most" : "some"; b.setAttribute("aria-label", `${g} g, ${w} mm: ${c.shook} of ${c.of} objects survive every shake`);
    b.onclick = () => design(k); return b;
  })]));
  $("grid").append(cell("p", "Rows: load. Columns: widest object in mm. Numbers: test objects that survive every shake."));

  el.querySelectorAll("[data-tab]").forEach(b => { b.onclick = () => tab(b.dataset.tab); });
  el.querySelectorAll("[data-mode]").forEach(b => { b.onclick = () => mode(b.dataset.mode); });
  $("play").onclick = () => { S.play = !S.play; if (S.play && S.u >= 1) S.u = 0; ui(); };
  $("bar").oninput = () => { const v = +$("bar").value / 1000; S.play = false; S.move = null; $("play").textContent = "Play"; if (S.mode === "explode") S.goal = v; else S.u = v; S.dirty = 3; };
  const zoom = f => { S.spin = false; const T = ctl.target.clone(); S.move = { t: 0, ms: 350, p0: cam.position.clone(), t0: T, T, P: cam.position.clone().sub(T).multiplyScalar(f).clampLength(1.6, 14).add(T) }; };
  $("in").onclick = () => zoom(0.72); $("out").onclick = () => zoom(1.38);
  if (el.requestFullscreen) $("full").onclick = () => (document.fullscreenElement ? document.exitFullscreen() : el.requestFullscreen()); else $("full").hidden = true;
  canvas.addEventListener("wheel", e => { if (e.ctrlKey || document.fullscreenElement) { e.preventDefault(); S.move = null; S.spin = false; const v = cam.position.clone().sub(ctl.target); cam.position.copy(v.multiplyScalar(Math.exp(e.deltaY * 0.006)).clampLength(1.6, 14).add(ctl.target)); S.dirty = 3; } }, { passive: false });
  ctl.addEventListener("start", () => { S.spin = false; S.move = null; });

  // part names on hover, single out on click
  const ray = new THREE.Raycaster(), tip = $("tip"); let ptr = null, down = null;
  const hit = e => {
    const b = canvas.getBoundingClientRect(); ray.setFromCamera(new THREE.Vector2((e.clientX - b.left) / b.width * 2 - 1, 1 - (e.clientY - b.top) / b.height * 2), cam);
    const list = [...S.cur.parts.map(p => p.o), ...S.cur.things.filter(o => o.visible)].filter(o => !S.focus || o === S.focus);
    return ray.intersectObjects(list, false)[0]?.object || null;
  };
  const light = o => {
    if (S.hover === o) return;
    S.hover?.material.emissive.setHex(0); S.hover = o; o?.material.emissive.setHex(0xff7a28); if (o) o.material.emissiveIntensity = 0.16; S.dirty = 1;
  };
  canvas.addEventListener("pointermove", e => { if (e.pointerType === "mouse" && !e.buttons) ptr = e; });
  canvas.addEventListener("pointerleave", () => { ptr = null; light(null); tip.hidden = true; });
  canvas.addEventListener("pointerdown", e => { down = [e.clientX, e.clientY]; tip.hidden = true; });
  const name = (o, e) => {
    tip.hidden = !o; if (!o) return;
    const b = el.getBoundingClientRect(); tip.replaceChildren(cell("b", o.userData.label), cell("span", o.userData.note));
    tip.style.left = `${clamp(e.clientX - b.left + 16, 8, b.width - 210)}px`; tip.style.top = `${e.clientY - b.top + 16}px`;
  };
  canvas.addEventListener("click", e => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
    const o = hit(e); setPart(o && o !== S.focus ? o : null); name(o, e);
  });

  const size = () => {
    const w = canvas.clientWidth, h = canvas.clientHeight; if (!w || !h) return;
    cam.aspect = w / h; cam.fov = 2 * Math.atan(Math.tan(13 * Math.PI / 180) * Math.max(1, 1.4 / cam.aspect)) * 180 / Math.PI;   // keep the width in view on phones
    cam.updateProjectionMatrix(); st.size(w, h); S.dirty = 3;
  };
  new ResizeObserver(size).observe(canvas);
  let on = true, last = 0; new IntersectionObserver(e => { on = e[0].isIntersecting; }).observe(canvas);
  size(); cam.position.set(4.2, 2.6, 5.2); ctl.target.set(0, 0.44, 0); tab("gripper"); S.spin = !CALM;
  const was = new THREE.Vector3(), wasQ = new THREE.Quaternion(); let spun = 0;
  st.r.setAnimationLoop(now => {
    const real = now - last, dt = Math.min(100, real); last = now; if (!on || !S.cur) return;
    let moving = S.dirty > 0; S.dirty = Math.max(0, S.dirty - 1);
    if (S.move) {
      const m = S.move; m.t = Math.min(1, m.t + dt / m.ms); const x = ease(m.t);
      ctl.target.lerpVectors(m.t0, m.T, x);
      const a = new THREE.Spherical().setFromVector3(m.p0.clone().sub(m.t0)), b = new THREE.Spherical().setFromVector3(m.P.clone().sub(m.T));   // swing around, never through, the model
      let d = b.theta - a.theta; d -= 2 * Math.PI * Math.round(d / (2 * Math.PI));
      cam.position.setFromSpherical(new THREE.Spherical(a.radius + (b.radius - a.radius) * x, a.phi + (b.phi - a.phi) * x, a.theta + d * x)).add(ctl.target);
      if (m.t >= 1) S.move = null;
    } else if (S.spin && S.mode === "look") {      // one slow turn, then rest so the picture can refine
      spun += dt; const w = 0.00042 * Math.min(1, spun / 900, Math.max(0, 15000 - spun) / 1800); ctl.autoRotate = false;
      cam.position.sub(ctl.target).applyAxisAngle(cam.up, w * dt).add(ctl.target); if (spun > 15000) S.spin = false;
    }
    ctl.update();
    if (Math.abs((S.goal || 0) - S.ex) > 0.0005) { S.ex += (S.goal - S.ex) * (1 - Math.exp(-dt / 130)); S.cur.explode(S.ex); moving = true; if (S.mode === "explode" && document.activeElement !== $("bar")) $("bar").value = S.ex * 1000; }
    if (S.mode === "grasp" || S.mode === "move") {
      const T = S.mode === "grasp" ? S.cur.D.trials[S.k] : null, len = T ? T.n / 30 : S.cur.kind === "hand" ? S.cur.D.n / 30 : 4;
      if (S.play) { S.hold = S.u >= 1 ? (S.hold || 0) + dt : 0; S.u = Math.min(1, S.u + dt / 1000 / len); if (S.hold > 900) S.u = 0; moving ||= S.u < 1; }
      if (T) S.cur.trial(S.k, S.u); else S.cur.motion(S.cur.kind === "hand" ? S.u : 0.5 - 0.5 * Math.cos(S.u * 2 * Math.PI));
      if (S.play) $("bar").value = S.u * 1000;
      const sec = S.u * len;
      $("time").textContent = T ? PHASES[S.cur.kind].filter(p => p[0] <= sec + 1e-6).pop()[1] : S.cur.kind === "hand" ? `${sec.toFixed(1)} s` : `${Math.round((0.5 - 0.5 * Math.cos(S.u * 2 * Math.PI)) * S.cur.D.meta.limit)}°`;
    } else $("time").textContent = "";
    if (!was.equals(cam.position) || wasQ.angleTo(cam.quaternion) > 1e-5) moving = true;
    was.copy(cam.position); wasQ.copy(cam.quaternion);
    if (ptr && !moving) { const o = hit(ptr); light(o); name(o, ptr); canvas.style.cursor = o ? "pointer" : ""; ptr = null; }
    st.target.copy(ctl.target);
    if ((moving || st.n < STILL) && st.pace(real)) size();
    st.frame(moving);
  });
  ui();
}
start(document.getElementById("viewer"));

// The isometric 3D office. Built with Three.js (vendor/three.module.min.js, MIT).
// createOffice(container, { onSelect }) returns { update(data), setFrontDesk(pm), setSelected(name), resize(), setVisible(on) }.
import * as THREE from "/vendor/three.module.min.js";

const STATE_COLOR = { working: 0x35c486, recent: 0xf0b232, blocked: 0xf0564a, present: 0x6fa3d8, away: 0x8a8fa8 };
const SKIN = [0xf2c9a5, 0xe0a97f, 0xc68a5e, 0x9c6a45, 0xf6d7bd];
const HAIR = [0x2b2320, 0x5a3a22, 0xa8672e, 0xd9b25f, 0x7a2f2f, 0x444a57];
const CORRIDORS = [-2.2, 2.6], CONNECTOR_X = -0.8;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

function hash(name) { let n = 7; for (const c of name) n = (n * 31 + c.charCodeAt(0)) >>> 0; return n; }
const V = (x, z) => new THREE.Vector3(x, 0, z);

/* Where everyone sits. `via` is the walk from a corridor to the seat, corridor point first. */
function backDesk(x) { return { desk: [x, -4.5], seat: V(x, -5.25), via: [V(x + 1.3, -2.2), V(x + 1.3, -5.25)] }; }
function midDesk(x) { return { desk: [x, 0.5], seat: V(x, -0.25), via: [V(x, -2.2)] }; }
function frontDesk(x) { return { desk: [x, 4.8], seat: V(x, 4.05), via: [V(x, 2.6)] }; }
const TABLE = V(5.6, -4.7);
function tableSeat(deg) {
  const a = deg * Math.PI / 180, seat = V(TABLE.x + Math.cos(a) * 1.75, TABLE.z + Math.sin(a) * 1.75);
  return { seat, via: [V(1.2, -2.2), V(1.2, -3.5)], face: Math.atan2(TABLE.x - seat.x, TABLE.z - seat.z), table: true };
}
/* Desks per room. Agents are given a desk in their room as they first appear; when a room is
   full they take any free desk, and with no desk left they stay in the break area. */
function makeSlots() {
  return {
    "Lead": [backDesk(-8.3)], "Workshop": [backDesk(-4.3)],
    "Review room": [tableSeat(-150), tableSeat(-90), tableSeat(-30), tableSeat(150), tableSeat(30)],
    "Checks": [midDesk(-8), midDesk(-5.5), midDesk(-3)],
    "Studio": [midDesk(1.6), midDesk(4.1), midDesk(6.6)],
    "Back office": [frontDesk(-7), frontDesk(-4.5), frontDesk(-2), frontDesk(0.5), frontDesk(3)],
  };
}
/* The project manager's desk, near the entrance. Only there while the page shows one customer. */
const FRONT = { desk: [-7.6, 6.6], seat: V(-7.6, 5.85), via: [V(-8.7, 2.6), V(-8.7, 5.85)] };
/* Break spots for agents with nothing running. */
const BREAK = [
  { seat: V(7.2, 4.5), via: [V(5.9, 2.6), V(5.9, 5.3), V(7.2, 5.3)], face: 0, sit: true },      // sofa
  { seat: V(8.3, 4.5), via: [V(5.9, 2.6), V(5.9, 5.3), V(8.3, 5.3)], face: 0, sit: true },
  { seat: V(9.4, 4.5), via: [V(5.9, 2.6), V(5.9, 5.3), V(9.4, 5.3)], face: 0, sit: true },
  { seat: V(-9.5, 3.4), via: [V(-9.5, 2.6)], face: -Math.PI / 2, sip: true }, // coffee machine
  { seat: V(-9.5, 5.6), via: [V(-8.7, 2.6), V(-8.7, 5.6)], face: -Math.PI / 2, sip: true }, // water cooler
  { seat: V(10.3, 2.9), via: [V(10.3, 2.6)], face: 0 },
  { seat: V(4.9, 4.4), via: [V(4.9, 2.6)], face: Math.PI / 2 },
  { seat: V(-0.8, -3.4), via: [V(-0.8, -2.2)], face: Math.PI },               // at the bookshelf
  { seat: V(-6.4, -6.1), via: [V(-6.4, -2.2)], face: Math.PI },               // at the window
  { seat: V(9.6, 0.4), via: [V(9.6, -2.2)], face: Math.PI / 2 },
  { seat: V(-10.1, -0.6), via: [V(-10.1, -2.2)], face: -Math.PI / 2 },
  { seat: V(5.2, 6.3), via: [V(5.2, 2.6)], face: 0 },
  { seat: V(-1.2, 6.5), via: [V(-0.8, 2.6)], face: 0 },
  { seat: V(-3.3, 6.5), via: [V(-0.8, 2.6), V(-0.8, 6.5)], face: 0 },
  { seat: V(10.2, 6.4), via: [V(10.4, 2.6)], face: Math.PI },
  { seat: V(-10, 1.3), via: [V(-10, 2.6)], face: -Math.PI / 2 },
];

function route(from, to) {
  // corridor point of `from` -> along the corridors -> corridor point of `to` -> seat
  const out = [...from.via].reverse(), a = from.via[0], b = to.via[0];
  if (a.z !== b.z) out.push(V(CONNECTOR_X, a.z), V(CONNECTOR_X, b.z));
  out.push(...to.via, to.seat);
  return out.map(p => p.clone());
}

/* Themes change colours, surfaces and a few props; the layout and what the room shows stay the same.
   map: colour for colour; tint: applied to every other colour. */
const saturate = c => { const k = new THREE.Color(c), h = {}; k.getHSL(h); return h.s < 0.08 ? c : k.setHSL(h.h, Math.min(1, h.s * 1.35 + 0.12), h.l).getHex(); };
const earthy = c => { const k = new THREE.Color(c), h = {}; k.getHSL(h); return k.setHSL(h.h, h.s * 0.8, h.l * 0.94).getHex(); };
export const THEMES = {
  office: { name: "Office", hemi: [0xfff4e0, 0x6b6f9c, 1.5], sun: [0xfff1d6, 2.2], rough: 0.85, map: {}, tint: c => c },
  bricks: { name: "Toy bricks", hemi: [0xffffff, 0x8fa4c8, 1.6], sun: [0xffffff, 2.3], rough: 0.32, tint: saturate,
    map: { 0xf3ead8: 0xf2f4f7, 0x2fb5a0: 0xe3262e, 0xe7c08c: 0xffd23f, 0xb98a55: 0x1f6fd1, 0x9a6a3c: 0xe3262e, 0x8f6a45: 0x2f7d3d,
           0x3d4a8a: 0x1f6fd1, 0x22253a: 0x2a2d34, 0x30344a: 0x3a3e48, 0xf1e2c6: 0xffd23f } },
  adventure: { name: "Adventure village", hemi: [0xffe2b0, 0x4a5a40, 1.7], sun: [0xffd9a0, 2.1], rough: 0.95, tint: earthy,
    map: { 0xf3ead8: 0x9b9a8c, 0x2fb5a0: 0x5d4630, 0xffffff: 0xe6d7b5, 0x22253a: 0x3a2a1c, 0x30344a: 0x4b3626, 0x3d4a8a: 0x7a5230,
           0x2c7fb8: 0x8a5a34, 0x3d4fb8: 0x8a3b2e, 0x3345a3: 0x742f25, 0x2b3050: 0x4a3b2a, 0xb4bccb: 0x9aa08e, 0x7d8794: 0x6f7566,
           0x39408f: 0x7a2f2f, 0x9aa0b8: 0x5d4630, 0x4a4f6e: 0x5d4630, 0x2b2f4a: 0x3a2a1c, 0x8f6a45: 0x6b4a2d } },
};

function floorCanvas(theme, base = "#43a553", knob = "#52b862") {
  const c = document.createElement("canvas"); c.width = 512; c.height = 512;
  const g = c.getContext("2d");
  if (theme === "bricks") {                       // a studded baseplate
    g.fillStyle = base; g.fillRect(0, 0, 512, 512);
    for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) {
      const x = i * 64 + 32, y = j * 64 + 32;
      g.fillStyle = "rgba(0,0,0,.2)"; g.beginPath(); g.arc(x + 3, y + 4, 21, 0, 7); g.fill();
      g.fillStyle = knob; g.beginPath(); g.arc(x, y, 21, 0, 7); g.fill();
      g.fillStyle = "rgba(255,255,255,.16)"; g.beginPath(); g.arc(x - 5, y - 6, 9, 0, 7); g.fill();
    }
  } else if (theme === "adventure") {             // grass with a few flowers
    g.fillStyle = "#6c9648"; g.fillRect(0, 0, 512, 512);
    let r = 11; const rnd = () => (r = (r * 1103515245 + 12345) >>> 0) / 4294967296;
    for (let i = 0; i < 2600; i++) {
      g.fillStyle = ["#7aa653", "#5f873f", "#86b25d", "#648d43"][i % 4];
      g.fillRect(rnd() * 512, rnd() * 512, 2 + rnd() * 3, 5 + rnd() * 9);
    }
    for (let i = 0; i < 26; i++) { g.fillStyle = ["#f4e9a1", "#f2f2f2", "#e9a3c0"][i % 3]; g.beginPath(); g.arc(rnd() * 512, rnd() * 512, 3.2, 0, 7); g.fill(); }
  } else {                                        // wooden boards
    for (let i = 0; i < 16; i++) {
      g.fillStyle = ["#d9b381", "#d3ab77", "#dcb98a", "#cfa672"][(i * 7) % 4];
      g.fillRect(0, i * 32, 512, 32);
      g.fillStyle = "rgba(90,60,30,.28)"; g.fillRect(0, i * 32, 512, 1.5);
      for (let j = 0; j < 3; j++) g.fillRect(((i * 97 + j * 190) % 512), i * 32, 1.5, 32);
    }
  }
  return c;
}

/* The parts a theme of your own (config.json, "themes") may recolour, by the office colour they replace. */
const PARTS = { wall: 0xf3ead8, trim: 0x2fb5a0, desk: 0xe7c08c, deskLegs: 0xb98a55, chair: 0x3d4a8a, sofa: 0x3d4fb8, sofaBack: 0x3345a3, rug: 0x39408f, shelf: 0x9a6a3c };

export function createOffice(container, { onSelect, theme = "office", colors = null, smallTalk = () => true } = {}) {
  if (!THEMES[theme]) theme = "office";
  let T = THEMES[theme];
  if (colors) {
    const own = Object.fromEntries(Object.entries(colors).filter(([part]) => PARTS[part]).map(([part, hex]) => [PARTS[part], parseInt(hex.slice(1), 16)]));
    const ownSet = new Set(Object.values(own));
    T = { ...T, map: { ...T.map, ...own }, tint: c => (ownSet.has(c) ? c : THEMES[theme].tint(c)) };
  }
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  container.append(renderer.domElement);
  const tags = document.createElement("div");
  tags.className = "tags";
  container.append(tags);

  const scene = new THREE.Scene();
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200);
  const view = { az: 0.6, el: 0.5, zoom: 1, drift: 0 };
  scene.add(new THREE.HemisphereLight(...T.hemi));
  const sun = new THREE.DirectionalLight(...T.sun);
  sun.position.set(-9, 22, 14);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -17, right: 17, top: 14, bottom: -14, near: 1, far: 60 });
  sun.shadow.bias = -0.0004;
  scene.add(sun);

  const mats = new Map();
  function mat(color, extra) {
    color = T.map[color] ?? T.tint(color);
    const key = color + JSON.stringify(extra || {});
    if (!mats.has(key)) mats.set(key, new THREE.MeshStandardMaterial({ color, roughness: T.rough, ...extra }));
    return mats.get(key);
  }
  const studGeo = new THREE.CylinderGeometry(0.075, 0.075, 0.05, 12);
  function studs(parent, w, d, color, x, y, z, step = 0.3) {      // the knobs on top of a toy brick
    const nx = Math.max(1, Math.floor(w / step)), nz = Math.max(1, Math.floor(d / step));
    const m = new THREE.InstancedMesh(studGeo, mat(color), nx * nz), at = new THREE.Object3D();      // one draw call per patch
    for (let i = 0; i < nx; i++) for (let j = 0; j < nz; j++) {
      at.position.set(x - w / 2 + (i + 0.5) * w / nx, y + 0.025, z - d / 2 + (j + 0.5) * d / nz);
      at.updateMatrix(); m.setMatrixAt(i * nz + j, at.matrix);
    }
    m.castShadow = true; m.receiveShadow = true; parent.add(m);
  }
  function wallMat(wide) {                 // brick or stone courses on the two walls; plain in the office
    if (theme === "office") return undefined;
    const c = document.createElement("canvas"); c.width = c.height = 256;
    const g = c.getContext("2d"), stone = theme === "adventure";
    g.fillStyle = stone ? "#77766a" : "#d5dae2"; g.fillRect(0, 0, 256, 256);
    let r = 5; const rnd = () => (r = (r * 1103515245 + 12345) >>> 0) / 4294967296;
    for (let row = 0; row < 4; row++) for (let i = -1; i < 2; i++) {
      const v = stone ? 138 + Math.floor(rnd() * 34) : 242;
      g.fillStyle = stone ? `rgb(${v + 8},${v + 6},${v - 8})` : "#f2f4f7";
      g.fillRect(i * 128 + (row % 2) * 64 + 3, row * 64 + 3, 122, 58);
    }
    const tex = new THREE.CanvasTexture(c); tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(wide / 2, 2);
    tex.colorSpace = THREE.SRGBColorSpace;
    return new THREE.MeshStandardMaterial({ map: tex, roughness: T.rough });
  }
  function cone(parent, r, h, color, x, y, z, seg = 14) {
    const m = new THREE.Mesh(new THREE.CylinderGeometry(0.02, r, h, seg), mat(color));
    m.position.set(x, y, z); m.castShadow = true; parent.add(m); return m;
  }
  const flames = [];
  let fireflies = null;
  function box(parent, w, h, d, color, x, y, z, extra) {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), extra && extra.isMaterial ? extra : mat(color, extra));
    m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = true;
    parent.add(m); return m;
  }
  function cyl(parent, r, h, color, x, y, z, extra, seg = 24) {
    const m = new THREE.Mesh(new THREE.CylinderGeometry(r, r, h, seg), mat(color, extra));
    m.position.set(x, y, z); m.castShadow = true; m.receiveShadow = true;
    parent.add(m); return m;
  }

  /* ---------- the room ---------- */
  const room = new THREE.Group(); scene.add(room);
  {
    const c = floorCanvas(theme);
    const tex = new THREE.CanvasTexture(c); tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(5.5, 3.5);
    tex.colorSpace = THREE.SRGBColorSpace;
    const floor = box(room, 22.6, 0.5, 14.6, 0xffffff, 0, -0.25, 0, new THREE.MeshStandardMaterial({ map: tex, roughness: theme === "bricks" ? 0.4 : 0.9 }));
    floor.castShadow = false;
    box(room, 22.6, 0.5, 14.6, 0x8f6a45, 0, -0.76, 0).castShadow = false;   // the slab under the floor
  }
  const WALL = 0xf3ead8, TRIM = 0x2fb5a0;
  box(room, 22.6, 3.4, 0.3, WALL, 0, 1.7, -7.15, wallMat(22.6));        // back wall
  {
    const left = wallMat(14.6), plain = mat(WALL);         // its long face is the one along x
    const m = box(room, 0.3, 3.4, 14.6, WALL, -11.15, 1.7, 0);
    if (left) m.material = [left, left, plain, plain, plain, plain];
  }
  box(room, 22.3, 0.16, 0.05, TRIM, 0.15, 0.55, -6.98);
  box(room, 0.05, 0.16, 14.3, TRIM, -10.98, 0.55, 0.15);
  if (theme === "bricks") {
    studs(room, 22.6, 0.3, WALL, 0, 3.4, -7.15); studs(room, 0.3, 14.3, WALL, -11.15, 3.4, 0.15);
    [[0xe3262e, 0], [0x1f6fd1, 0.4], [0xffd23f, 0.8]].forEach(([color, y], i) => {       // loose bricks at the edge, clear of the vacuum
      box(room, 0.45, 0.4, 0.9, color, 11.0, y + 0.2, 0.2 + i * 0.15); studs(room, 0.45, 0.9, color, 11.0, y + 0.4, 0.2 + i * 0.15);
    });
    studs(room, 4.4, 3.2, 0x39408f, -8.3, 0.03, -4.9, 0.4); studs(room, 4.8, 3.6, 0xf0c15a, 8.2, 0.035, 5.0, 0.4);   // the rugs are plates
    studs(room, 3.6, 0.28, 0x3345a3, 8.3, 1.02, 3.93); studs(room, 0.6, 3.4, 0x4a4f6e, -10.5, 0.96, 4.4); studs(room, 1.7, 0.5, 0x9a6a3c, -0.8, 2.5, -6.7);
    // a wider baseplate around the room, with brick trees
    const plate = new THREE.CanvasTexture(floorCanvas("bricks", "#8f99a8", "#a3adbb")); plate.wrapS = plate.wrapT = THREE.RepeatWrapping;
    plate.repeat.set(9, 7); plate.colorSpace = THREE.SRGBColorSpace;
    box(room, 37, 0.2, 28.7, 0, 0, -1.11, 0, new THREE.MeshStandardMaterial({ map: plate, roughness: 0.45 })).castShadow = false;
    // tall things only behind the walls, so nothing stands between you and the room
    [[-13.6, -9.6], [-8.4, -10.4], [-3, -9.6], [2.6, -10.6], [8, -9.8], [13, -10.2], [-14.2, -4.6], [-13.8, 0.8], [-14.6, 5.6]].forEach(([x, z], i) => {
      const g = new THREE.Group(); g.position.set(x, -1.01, z); room.add(g);
      const tall = 3 + (i % 3) * 2;
      for (let k = 0; k < tall; k++) box(g, 0.5, 0.4, 0.5, 0x8a5a34, 0, 0.2 + k * 0.4, 0);
      [2.0, 1.6, 1.0].forEach((w, k) => { box(g, w, 0.4, w, [0x2f9e5b, 0x3fb86c, 0x2f9e5b][k], 0, tall * 0.4 + 0.2 + k * 0.4, 0); studs(g, w, w, 0x3fb86c, 0, tall * 0.4 + 0.4 + k * 0.4, 0, 0.33); });
    });
    [[12.6, 3.4, 0x2f9e5b], [13.4, -2.2, 0x3fb86c], [-6.5, 8.8, 0x2f9e5b], [5.2, 9.2, 0x3fb86c], [10.6, 8.6, 0x2f9e5b]].forEach(([x, z, color]) => {      // low bushes
      box(room, 0.9, 0.4, 0.9, color, x, -0.81, z); studs(room, 0.9, 0.9, color, x, -0.61, z);
    });
    [[12.4, 1.6, 0xe3262e], [12.9, 0.4, 0xffd23f], [-1.2, 8.6, 0xf2f4f7], [1.9, 8.9, 0xe3262e], [7.6, 8.4, 0xffd23f], [-9.6, 8.5, 0xe3262e], [13.1, 5.6, 0xf2f4f7]].forEach(([x, z, color]) => {    // flowers
      cyl(room, 0.05, 0.5, 0x2f9e5b, x, -0.76, z, {}, 8); cyl(room, 0.2, 0.1, color, x, -0.48, z, {}, 10); cyl(room, 0.08, 0.06, 0xffd23f, x, -0.4, z, {}, 10);
    });
  }
  if (theme === "adventure") {
    [-7.4, -4.4, -1.4].forEach(x => {                 // torches between the windows
      box(room, 0.08, 0.5, 0.08, 0x5a3a22, x, 1.95, -6.92);
      const flame = box(room, 0.16, 0.22, 0.16, 0, x, 2.3, -6.92, new THREE.MeshStandardMaterial({ color: 0xffb347, emissive: 0xff8a1f, emissiveIntensity: 1.2 }));
      flame.castShadow = false; flames.push(flame.material);
    });
    [[-10.3, 0xb8343a], [0.4, 0x2f6f8f]].forEach(([x, color]) => {                       // banners
      box(room, 0.8, 0.06, 0.06, 0x5a3a22, x, 3.05, -6.95); box(room, 0.66, 1.5, 0.03, color, x, 2.28, -6.96);
      box(room, 0.3, 0.3, 0.035, 0xe2c044, x, 2.45, -6.95).rotation.z = Math.PI / 4;
    });
    [[-10.45, -6.45], [-10.4, -5.7]].forEach(([x, z]) => {                                // barrels in the back corner
      cyl(room, 0.3, 0.8, 0x8a5a34, x, 0.4, z, {}, 14); cyl(room, 0.31, 0.06, 0x3a2a1c, x, 0.2, z, {}, 14); cyl(room, 0.31, 0.06, 0x3a2a1c, x, 0.62, z, {}, 14);
    });
    box(room, 0.5, 0.4, 0.8, 0x7a5230, 11.0, 0.2, 0.2); box(room, 0.54, 0.16, 0.84, 0x5a3a22, 11.0, 0.48, 0.2);   // a chest, clear of the slime
    box(room, 0.56, 0.16, 0.1, 0xe2c044, 11.0, 0.36, 0.2);
    [[-2.9, 0xb8343a], [0.1, 0x2f6f8f], [3.1, 0x3f8a55]].forEach(([z, color]) => {         // shields between the left windows
      const s = cyl(room, 0.42, 0.08, color, -10.96, 2.2, z, {}, 20); s.rotation.z = Math.PI / 2;
      const boss = cyl(room, 0.12, 0.12, 0xe2c044, -10.93, 2.2, z, {}, 12); boss.rotation.z = Math.PI / 2;
    });
    {                                                 // a campfire where the coffee table stood
      const g = new THREE.Group(); g.position.set(8.3, 0, 6.1); room.add(g);
      for (let i = 0; i < 9; i++) box(g, 0.2, 0.14, 0.16, [0x8d8c80, 0x7a796e, 0x9a998c][i % 3], Math.cos(i * 0.7) * 0.5, 0.07, Math.sin(i * 0.7) * 0.5).rotation.y = -i * 0.7;
      [0, 1, 2].forEach(i => { const log = box(g, 0.7, 0.1, 0.12, 0x5a3a22, 0, 0.1, 0); log.rotation.y = i * Math.PI / 3; });
      [[0.2, 0.55, 0xff8a1f, 0.3], [0.11, 0.4, 0xffd166, 0.33]].forEach(([r, h, color, y]) => {
        const m = new THREE.Mesh(new THREE.CylinderGeometry(0.01, r, h, 8), new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.3 }));
        m.position.y = y + 0.1; g.add(m); flames.push(m.material);
      });
    }
    // outside: a meadow with pines, a well and a signpost
    const meadow = new THREE.CanvasTexture(floorCanvas("adventure")); meadow.wrapS = meadow.wrapT = THREE.RepeatWrapping;
    meadow.repeat.set(9, 9); meadow.colorSpace = THREE.SRGBColorSpace;
    const land = new THREE.Mesh(new THREE.CylinderGeometry(21, 21, 0.2, 48), new THREE.MeshStandardMaterial({ map: meadow, roughness: 1, color: 0xc9d6b8 }));
    land.position.y = -1.11; land.receiveShadow = true; room.add(land);
    // tall pines only behind the walls, so nothing stands between you and the room
    [[-13.8, -9.4, 1.7], [-10.6, -11.6, 2.1], [-7.5, -10.2, 1.9], [-4.2, -12, 2.2], [-1, -10.6, 1.6], [2.6, -12.2, 2.1], [6, -10, 2], [9.4, -11.8, 2.2],
     [12.5, -9.6, 1.7], [15.2, -11, 1.9], [-14, -2, 1.8], [-16, -6, 2.1], [-14.4, 5, 1.6], [-16.2, 1.6, 2], [-15.4, 9, 1.8]].forEach(([x, z, k]) => {
      const g = new THREE.Group(); g.position.set(x, -1.01, z); room.add(g);
      cyl(g, 0.18 * k, 1.0 * k, 0x6b4a2d, 0, 0.5 * k, 0, {}, 8);
      cone(g, 1.1 * k, 1.6 * k, 0x2f6b3a, 0, 1.6 * k, 0, 9); cone(g, 0.85 * k, 1.4 * k, 0x37794a, 0, 2.5 * k, 0, 9); cone(g, 0.55 * k, 1.1 * k, 0x3f8a55, 0, 3.3 * k, 0, 9);
    });
    [[12.8, 5.4, 0.5], [14.2, -2.6, 0.7], [-5.6, 9, 0.6], [4.6, 9.6, 0.5], [10.4, 8.8, 0.6], [-10.2, 8.6, 0.5]].forEach(([x, z, k]) => {    // bushes and rocks in front
      box(room, 1.0 * k + 0.3, 0.5 * k + 0.1, 0.9 * k + 0.3, 0x3f8a55, x, -1.01 + (0.5 * k + 0.1) / 2, z).rotation.y = x;
      box(room, 0.4, 0.26, 0.34, 0x8d8c80, x + 0.9, -0.88, z + 0.3).rotation.y = z;
    });
    {                                                 // the well
      const g = new THREE.Group(); g.position.set(13.2, -1.01, 1.4); room.add(g);
      cyl(g, 0.7, 0.7, 0x8d8c80, 0, 0.35, 0, {}, 14); cyl(g, 0.52, 0.04, 0x2f6f8f, 0, 0.71, 0, {}, 14);
      box(g, 0.1, 1.5, 0.1, 0x5a3a22, -0.6, 1.1, 0); box(g, 0.1, 1.5, 0.1, 0x5a3a22, 0.6, 1.1, 0); cone(g, 1.0, 0.6, 0xb8343a, 0, 2.1, 0, 4).rotation.y = Math.PI / 4;
    }
    {                                                 // the signpost
      const g = new THREE.Group(); g.position.set(1.6, -1.01, 8.9); room.add(g);
      box(g, 0.12, 1.9, 0.12, 0x5a3a22, 0, 0.95, 0); box(g, 0.9, 0.24, 0.06, 0xb98a55, 0.3, 1.6, 0.08); box(g, 0.9, 0.24, 0.06, 0xb98a55, -0.3, 1.2, 0.08);
    }
    {                                                 // fireflies
      const n = 46, pos = new Float32Array(n * 3);
      let r = 3; const rnd = () => (r = (r * 1103515245 + 12345) >>> 0) / 4294967296;
      for (let i = 0; i < n; i++) pos.set([(rnd() - 0.5) * 30, 0.8 + rnd() * 3.2, (rnd() - 0.5) * 22], i * 3);
      const geo = new THREE.BufferGeometry(); geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
      fireflies = new THREE.Points(geo, new THREE.PointsMaterial({ color: 0xfff2a0, size: 3.2, sizeAttenuation: false, transparent: true, opacity: 0.9 }));
      scene.add(fireflies);
    }
  }
  const sky = hour => (hour >= 7 && hour < 18 ? 0xa9dcf7 : hour >= 18 && hour < 21 ? 0xf2a66b : 0x1d2547);
  const glassMat = new THREE.MeshStandardMaterial({ color: sky(new Date().getHours()), emissive: sky(new Date().getHours()), emissiveIntensity: 0.55 });
  function windowAt(x, z, alongX) {
    const g = new THREE.Group(); g.position.set(x, 1.95, z); if (!alongX) g.rotation.y = Math.PI / 2; room.add(g);
    box(g, 1.9, 1.5, 0.06, 0xffffff, 0, 0, 0.02).castShadow = false;
    const pane = box(g, 1.7, 1.3, 0.06, 0, 0, 0, 0.04, glassMat); pane.castShadow = false;
    box(g, 0.06, 1.3, 0.08, 0xffffff, 0, 0, 0.05); box(g, 1.7, 0.06, 0.08, 0xffffff, 0, 0, 0.05);
    box(g, 2.0, 0.08, 0.22, 0xffffff, 0, -0.78, 0.1);
  }
  [-8.9, -5.9, -2.9].forEach(x => windowAt(x, -7, true));
  [-4.4, -1.4, 1.6, 4.6].forEach(z => windowAt(-11, z, false));

  // rugs
  box(room, 4.4, 0.03, 3.2, 0x39408f, -8.3, 0.015, -4.9).castShadow = false;
  box(room, 5.4, 0.03, 4.2, 0xd96b4f, 8.2, 0.015, 5.0).castShadow = false;
  box(room, 4.8, 0.03, 3.6, 0xf0c15a, 8.2, 0.02, 5.0).castShadow = false;

  // bookshelf on the back wall
  {
    const g = new THREE.Group(); g.position.set(-0.8, 0, -6.7); room.add(g);
    box(g, 1.7, 2.5, 0.5, 0x9a6a3c, 0, 1.25, 0);
    const colors = [0xe0564a, 0x3f8fd6, 0xf0b232, 0x35c486, 0x9b6bd6, 0xf2f2f2];
    for (let s = 0; s < 4; s++) for (let i = 0; i < 9; i++)
      box(g, 0.13, 0.36 + ((i * 7 + s) % 3) * 0.05, 0.3, colors[(i + s * 2) % colors.length], -0.62 + i * 0.155, 0.5 + s * 0.58, 0.14);
  }
  // wall clock (left wall)
  const clock = new THREE.Group(); clock.position.set(-10.97, 2.5, -6.1); clock.rotation.y = Math.PI / 2; room.add(clock);
  cyl(clock, 0.42, 0.06, 0x2b2f4a, 0, 0, 0).rotation.x = Math.PI / 2;
  cyl(clock, 0.36, 0.07, 0xffffff, 0, 0, 0).rotation.x = Math.PI / 2;
  const hourHand = new THREE.Group(), minHand = new THREE.Group(); clock.add(hourHand, minHand);
  box(hourHand, 0.05, 0.2, 0.02, 0x22253a, 0, 0.1, 0.05); box(minHand, 0.035, 0.3, 0.02, 0x22253a, 0, 0.15, 0.06);

  // plants
  function plant(x, z, s = 1) {
    const g = new THREE.Group(); g.position.set(x, 0, z); g.scale.setScalar(s); room.add(g);
    cyl(g, 0.24, 0.4, 0xc7603c, 0, 0.2, 0);
    const leaves = new THREE.Group(); leaves.position.y = 0.4; g.add(leaves);
    for (let i = 0; i < 7; i++) {
      const leaf = box(leaves, 0.12, 0.75 + (i % 3) * 0.18, 0.05, [0x2f9e5b, 0x3fb86c, 0x27864c][i % 3], 0, 0.35, 0);
      leaf.geometry.translate(0, 0.3, 0); leaf.position.y = 0;
      leaf.rotation.set(0.45 + (i % 2) * 0.2, i * 0.9, 0);
    }
    return leaves;
  }
  const plants = [plant(10.3, -1.6, 1.2), plant(5.0, 6.5), plant(-10.3, 6.6, 1.1), plant(-2.3, -6.4, 0.9)];

  /* ---------- furniture ---------- */
  const desks = {}, PLACES = {}, slots = makeSlots(), allSlots = Object.values(slots).flat();
  function chair(x, z, face, color = 0x3d4a8a) {
    const g = new THREE.Group(); g.position.set(x, 0, z); g.rotation.y = face; room.add(g);
    box(g, 0.52, 0.08, 0.5, color, 0, 0.44, 0); box(g, 0.52, 0.55, 0.08, color, 0, 0.74, -0.24);
    cyl(g, 0.04, 0.42, 0x22253a, 0, 0.21, 0); cyl(g, 0.24, 0.04, 0x22253a, 0, 0.03, 0);
    return g;
  }
  function laptop(parent, x, y, z, face) {
    const g = new THREE.Group(); g.position.set(x, y, z); g.rotation.y = face; parent.add(g);
    box(g, 0.42, 0.025, 0.3, 0x30344a, 0, 0.012, 0);
    const screenMat = new THREE.MeshStandardMaterial({ color: 0x15182a, emissive: 0x000000, emissiveIntensity: 1 });
    const lid = box(g, 0.42, 0.28, 0.02, 0, 0, 0.15, 0.16, new THREE.MeshStandardMaterial({ color: 0x30344a }));
    const screen = box(g, 0.38, 0.24, 0.012, 0, 0, 0.15, 0.147, screenMat); screen.castShadow = false;
    const logo = box(g, 0.08, 0.08, 0.012, 0, 0, 0.15, 0.173, new THREE.MeshStandardMaterial({ color: 0x555a78, emissive: 0x000000 }));
    return { screenMat, logoMat: logo.material, lid };
  }
  function deskAt([x, z], wide) {
    const g = new THREE.Group(); g.position.set(x, 0, z); room.add(g);
    const w = wide ? 2.2 : 1.7;
    box(g, w, 0.08, 0.85, 0xe7c08c, 0, 0.75, 0);
    if (theme === "bricks") studs(g, w, 0.2, 0xe7c08c, 0, 0.79, -0.3);
    box(g, 0.08, 0.71, 0.75, 0xb98a55, -w / 2 + 0.08, 0.355, 0); box(g, 0.08, 0.71, 0.75, 0xb98a55, w / 2 - 0.08, 0.355, 0);
    box(g, w - 0.2, 0.4, 0.05, 0xb98a55, 0, 0.5, 0.35);
    const lap = laptop(g, 0, 0.79, 0.05, 0);
    // a monitor too, with a status light on its back
    box(g, 0.06, 0.25, 0.06, 0x22253a, 0.5, 0.92, 0.2);
    box(g, 0.62, 0.4, 0.04, 0x22253a, 0.5, 1.2, 0.2);
    const light = box(g, 0.2, 0.05, 0.02, 0, 0.5, 1.2, 0.225, new THREE.MeshStandardMaterial({ color: 0x555a78, emissive: 0x000000 }));
    cyl(g, 0.07, 0.14, 0xf4f1ea, -w / 2 + 0.3, 0.86, -0.1);          // mug
    box(g, 0.3, 0.02, 0.22, 0xffffff, -0.5, 0.8, 0.12);               // paper
    return { lap, lightMat: light.material, chair: chair(x, z - 0.75, 0), group: g };
  }
  allSlots.forEach((slot, i) => { if (slot.desk) slot.furn = deskAt(slot.desk, i === 0); });
  box(room, 0.5, 0.42, 0.42, 0xd9483b, -3.0, 0.21, -5.9);   // Bo's toolbox
  box(room, 0.56, 0.05, 0.1, 0x30344a, -3.0, 0.47, -5.9);

  // review room: glass walls, round table, whiteboard
  {
    const glass = new THREE.MeshStandardMaterial({ color: 0xbfe6ff, transparent: true, opacity: 0.16, roughness: 0.1 });
    const frame = (w, h, d, x, y, z) => box(room, w, h, d, 0x22253a, x, y, z);
    const pane = (w, d, x, z) => { const m = box(room, w, 2.6, d, 0, x, 1.3, z, glass); m.castShadow = false; m.receiveShadow = false; };
    pane(0.05, 4.4, 0.1, -4.8); pane(7.9, 0.05, 6.35, -2.5);
    frame(0.08, 2.7, 0.08, 0.1, 1.35, -2.55); frame(0.08, 2.7, 0.08, 2.4, 1.35, -2.5); frame(0.08, 2.7, 0.08, 10.3, 1.35, -2.5);
    frame(0.08, 0.08, 4.5, 0.1, 2.66, -4.8); frame(7.95, 0.08, 0.08, 6.35, 2.66, -2.5); frame(2.3, 0.08, 0.08, 1.25, 2.66, -2.5);
    frame(0.08, 2.7, 0.08, 6.35, 1.35, -2.5);
    cyl(room, 1.25, 0.08, 0xf1e2c6, TABLE.x, 0.75, TABLE.z, {}, 40); cyl(room, 0.14, 0.72, 0x9a6a3c, TABLE.x, 0.36, TABLE.z);
    box(room, 3.4, 1.5, 0.06, 0xffffff, 6.6, 1.9, -6.97); box(room, 3.5, 0.08, 0.1, 0x9aa0b8, 6.6, 1.12, -6.95);
    [[0xf0564a, -1.1, .3, .9], [0x35c486, -.2, .1, .7], [0x3f8fd6, .7, .35, 1.1], [0xf0b232, -.6, -.35, 1.3], [0x9b6bd6, .9, -.3, .6]]
      .forEach(([c, dx, dy, w]) => box(room, w, 0.07, 0.02, c, 6.6 + dx, 1.9 + dy, -6.93, { emissive: c, emissiveIntensity: 0.25 }).castShadow = false);
    for (const p of slots["Review room"]) {
      const dir = V(TABLE.x - p.seat.x, TABLE.z - p.seat.z).normalize();
      const lap = laptop(room, p.seat.x + dir.x * 0.95, 0.79, p.seat.z + dir.z * 0.95, p.face);
      p.furn = { lap, lightMat: null, chair: chair(p.seat.x, p.seat.z, p.face, 0x2c7fb8), group: null };
    }
  }
  function assign(name, roomName) {
    const slot = (slots[roomName] || slots["Back office"]).find(s => !s.owner) || allSlots.find(s => !s.owner);
    if (!slot) return null;
    slot.owner = name; PLACES[name] = slot; desks[name] = slot.furn;
    for (const o of [slot.furn.group, slot.furn.chair]) if (o) o.traverse(m => { m.userData.agent = name; });
    return slot;
  }
  // easel in the studio
  { const g = new THREE.Group(); g.position.set(8.6, 0, 0.3); g.rotation.y = -0.5; room.add(g);
    box(g, 0.06, 1.7, 0.06, 0x9a6a3c, -0.4, 0.85, 0); box(g, 0.06, 1.7, 0.06, 0x9a6a3c, 0.4, 0.85, 0);
    box(g, 1.0, 0.8, 0.05, 0xffffff, 0, 1.2, 0.06);
    box(g, 0.4, 0.3, 0.02, 0xf0564a, -0.2, 1.3, 0.09); box(g, 0.35, 0.35, 0.02, 0x3f8fd6, 0.2, 1.1, 0.09); box(g, 0.3, 0.2, 0.02, 0xf0b232, 0.15, 1.42, 0.09); }
  // lounge: sofa and coffee table
  { const g = new THREE.Group(); g.position.set(8.3, 0, 4.35); room.add(g);
    box(g, 3.6, 0.42, 1.0, 0x3d4fb8, 0, 0.26, 0); box(g, 3.6, 0.6, 0.28, 0x3345a3, 0, 0.72, -0.42);
    box(g, 0.28, 0.6, 1.0, 0x3345a3, -1.8, 0.5, 0); box(g, 0.28, 0.6, 1.0, 0x3345a3, 1.8, 0.5, 0);
    if (theme !== "adventure") {            // the village has a campfire here instead
      box(room, 1.5, 0.08, 0.7, 0xe7c08c, 8.3, 0.42, 6.1); box(room, 1.3, 0.36, 0.5, 0xb98a55, 8.3, 0.2, 6.1);
      cyl(room, 0.07, 0.14, 0xf0564a, 8.0, 0.53, 6.1); box(room, 0.3, 0.03, 0.22, 0x35c486, 8.6, 0.48, 6.15);
    } }
  // kitchen counter on the left wall: a coffee pot and a water cooler, decoration only
  box(room, 0.8, 0.9, 3.6, 0xf3ead8, -10.5, 0.45, 4.4); box(room, 0.86, 0.06, 3.7, 0x4a4f6e, -10.5, 0.93, 4.4);
  function tank(z, color, base) {
    const g = new THREE.Group(); g.position.set(-10.5, 0.96, z); room.add(g);
    box(g, 0.5, 0.18, 0.5, base, 0, 0.09, 0);
    const glass = cyl(g, 0.21, 0.8, 0xdff3ff, 0, 0.58, 0, { transparent: true, opacity: 0.28, roughness: 0.1 });
    glass.castShadow = false;
    const liquid = cyl(g, 0.18, 0.76, color, 0, 0.2, 0, { emissive: color, emissiveIntensity: 0.25 });
    liquid.geometry.translate(0, 0.38, 0); liquid.castShadow = false;
    box(g, 0.5, 0.08, 0.5, base, 0, 1.02, 0);
    return { liquid, anchor: g };
  }
  const brew = theme === "adventure" ? [0x9b4dca, 0x3fd07a] : [0x7a4a22, 0x4fb3f0];       // potions in the village
  tank(3.4, brew[0], 0x2b2f4a).liquid.scale.y = 0.6; tank(5.6, brew[1], 0xffffff).liquid.scale.y = 0.8;

  /* ---------- characters ---------- */
  function makeCharacter(name, robot) {
    const n = hash(name);
    const shirt = new THREE.Color().setHSL((n % 360) / 360, 0.6, 0.55).getHex();
    const skin = robot ? 0xb4bccb : SKIN[n % SKIN.length], hair = HAIR[(n >>> 3) % HAIR.length], style = (n >>> 6) % 3;
    const g = new THREE.Group(), body = new THREE.Group(); g.add(body);
    const leg = x => { const p = new THREE.Group(); p.position.set(x, 0.55, 0); body.add(p); box(p, 0.17, 0.55, 0.2, robot ? 0x7d8794 : 0x2b3050, 0, -0.275, 0); return p; };
    const arm = x => { const p = new THREE.Group(); p.position.set(x, 1.04, 0); body.add(p); box(p, 0.13, 0.46, 0.15, shirt, 0, -0.2, 0); box(p, 0.13, 0.1, 0.15, skin, 0, -0.47, 0); return p; };
    const legL = leg(-0.12), legR = leg(0.12), armL = arm(-0.31), armR = arm(0.31);
    box(body, 0.48, 0.52, 0.3, shirt, 0, 0.81, 0);
    const head = new THREE.Group(); head.position.y = 1.08; body.add(head);
    box(head, 0.42, 0.4, 0.38, skin, 0, 0.2, 0);
    if (robot) {
      box(head, 0.34, 0.12, 0.02, 0x1d2233, 0, 0.23, 0.195);
      box(head, 0.08, 0.06, 0.02, 0, -0.08, 0.23, 0.205, new THREE.MeshStandardMaterial({ color: 0x7be0b3, emissive: 0x7be0b3, emissiveIntensity: 1.2 }));
      box(head, 0.08, 0.06, 0.02, 0, 0.08, 0.23, 0.205, new THREE.MeshStandardMaterial({ color: 0x7be0b3, emissive: 0x7be0b3, emissiveIntensity: 1.2 }));
      cyl(head, 0.015, 0.2, 0x7d8794, 0, 0.5, 0);
      g.userData.bulb = cyl(head, 0.05, 0.07, 0xf0564a, 0, 0.62, 0, { emissive: 0xf0564a, emissiveIntensity: 0.6 });
      if (theme === "adventure") {           // a stone golem with moss on it
        box(head, 0.3, 0.05, 0.26, 0x4f8a3a, -0.05, 0.425, 0.02); box(body, 0.2, 0.06, 0.32, 0x4f8a3a, 0.16, 1.09, 0);
      }
      if (theme === "bricks") studs(head, 0.16, 0.16, 0xb4bccb, -0.11, 0.4, 0);
    } else {
      box(head, 0.06, 0.07, 0.02, 0x22201d, -0.1, 0.22, 0.195); box(head, 0.06, 0.07, 0.02, 0x22201d, 0.1, 0.22, 0.195);
      box(head, 0.12, 0.03, 0.02, 0x8a4b3c, 0, 0.1, 0.195);
      box(head, 0.46, 0.14, 0.42, hair, 0, 0.42, 0); box(head, 0.46, 0.3, 0.1, hair, 0, 0.27, -0.17);
      if (style === 1) { box(head, 0.08, 0.34, 0.3, hair, -0.21, 0.2, -0.03); box(head, 0.08, 0.34, 0.3, hair, 0.21, 0.2, -0.03); }
      if (style === 2) box(head, 0.2, 0.18, 0.2, hair, 0, 0.56, -0.05);
      const cloth = new THREE.Color().setHSL(((n >>> 9) % 360) / 360, 0.5, 0.36).getHex();
      if (theme === "bricks") studs(head, 0.16, 0.16, hair, 0, style === 2 ? 0.65 : 0.49, style === 2 ? -0.05 : 0);
      if (theme === "adventure") {
        box(body, 0.46, 0.62, 0.04, cloth, 0, 0.76, -0.18);                                 // a cape
        if (style === 0) { cyl(head, 0.36, 0.04, cloth, 0, 0.51, 0, {}, 16); cone(head, 0.23, 0.46, cloth, 0, 0.76, 0); }    // a pointed hat
        else if (style === 1) { box(head, 0.5, 0.16, 0.46, cloth, 0, 0.47, -0.01); box(head, 0.5, 0.42, 0.1, cloth, 0, 0.26, -0.2); }   // a hood
        else box(head, 0.48, 0.06, 0.44, 0xe2c044, 0, 0.38, 0);                             // a circlet
      }
    }
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.5, 0.66, 40), new THREE.MeshBasicMaterial({ color: 0x8a8fa8, transparent: true, opacity: 0.8 }));
    ring.rotation.x = -Math.PI / 2; ring.position.y = 0.045; g.add(ring);
    g.traverse(o => { o.userData.agent = name; });
    scene.add(g);
    return { name, g, body, head, legL, legR, armL, armR, ring, phase: (n % 100) / 10,
             state: null, place: null, path: [], sitting: false, face: 0, spot: -1, placed: false };
  }
  const people = new Map();
  const spotTaken = new Array(BREAK.length).fill(null);
  function freeSpot(name) {
    const start = hash(name) % BREAK.length;
    for (let i = 0; i < BREAK.length; i++) { const k = (start + i * 5) % BREAK.length; if (!spotTaken[k]) return k; }
    return start;
  }
  function sendTo(p, place) {
    if (p.place === place) return;
    if (!p.placed || !p.place) { p.g.position.copy(place.seat); p.path = []; p.placed = true; p.face = place.face || 0; p.g.rotation.y = p.face; }
    else p.path = route(p.place, place);
    p.place = place;
  }

  /* ---------- labels ---------- */
  function label(cls) { const el = document.createElement("div"); el.className = cls; tags.append(el); return el; }
  const tagEls = new Map();
  const proj = new THREE.Vector3();
  function screen(x, y, z) {
    proj.set(x, y, z).project(camera);
    return [(proj.x + 1) / 2 * container.clientWidth, (1 - proj.y) / 2 * container.clientHeight];
  }
  function put(el, x, y) { el.style.transform = `translate(-50%, -100%) translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`; }
  function place2d(el, x, y, z) { put(el, ...screen(x, y, z)); }
  function placeTags() {
    // lowest on screen first; a tag that would cover one already placed is lifted above it
    const items = [...tagEls].map(([name, el]) => { const p = people.get(name).g.position, [x, y] = screen(p.x, p.y + 1.78, p.z);
      return { el, x, y, w: el.offsetWidth || 60, h: el.offsetHeight || 20 }; }).sort((a, b) => b.y - a.y);
    const placed = [];
    for (const it of items) {
      for (let pass = 0; pass < 4; pass++) {
        const hit = placed.find(o => Math.abs(o.x - it.x) < (o.w + it.w) / 2 && it.y > o.y - o.h - 2 && it.y - it.h < o.y + 2);
        if (!hit) break;
        it.y = hit.y - hit.h - 3;
      }
      placed.push(it); put(it.el, it.x, it.y);
    }
  }

  /* ---------- camera ---------- */
  function aim(drift = view.drift) {
    const az = view.az + drift, r = 40;
    camera.position.set(Math.sin(az) * Math.cos(view.el) * r, Math.sin(view.el) * r + 1.7, Math.cos(az) * Math.cos(view.el) * r);
    camera.lookAt(0, 1.7, 0);
    camera.updateMatrixWorld();
  }
  const corner = new THREE.Vector3();
  function resize() {
    // Fit the camera to the room as it is turned now, so the room fills the stage at any shape.
    const w = container.clientWidth, h = container.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    aim(0);
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const x of [-11.4, 11.4]) for (const z of [-7.4, 7.4]) for (const y of [-1.1, z < 0 || x < 0 ? 4.5 : 2.6]) {
      corner.set(x, y, z).applyMatrix4(camera.matrixWorldInverse);
      minX = Math.min(minX, corner.x); maxX = Math.max(maxX, corner.x); minY = Math.min(minY, corner.y); maxY = Math.max(maxY, corner.y);
    }
    const aspect = w / h, half = Math.max((maxX - minX) / 2, (maxY - minY) / 2 * aspect) * 1.02 / view.zoom;
    const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
    camera.left = cx - half; camera.right = cx + half; camera.top = cy + half / aspect; camera.bottom = cy - half / aspect;
    camera.updateProjectionMatrix();
  }
  let drag = null, moved = false;
  const dom = renderer.domElement;
  dom.addEventListener("pointerdown", e => { drag = { x: e.clientX, az: view.az }; moved = false; dom.setPointerCapture(e.pointerId); });
  dom.addEventListener("pointermove", e => {
    if (drag) {
      if (Math.abs(e.clientX - drag.x) > 4) moved = true;
      view.az = Math.max(0.12, Math.min(1.45, drag.az - (e.clientX - drag.x) * 0.005)); resize();
    } else dom.style.cursor = pick(e) ? "pointer" : "grab";
  });
  dom.addEventListener("pointerup", e => { if (drag && !moved && onSelect) onSelect(pick(e)); drag = null; });
  dom.addEventListener("wheel", e => {
    if (!e.ctrlKey && !e.metaKey) return;      // plain scrolling still scrolls the page
    e.preventDefault(); view.zoom = Math.max(0.7, Math.min(2.2, view.zoom * (e.deltaY < 0 ? 1.08 : 0.93))); resize();
  }, { passive: false });
  const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
  function pick(e) {
    const r = dom.getBoundingClientRect();
    mouse.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(mouse, camera);
    const hit = ray.intersectObjects(scene.children, true).find(h => h.object.userData.agent);
    return hit ? hit.object.userData.agent : null;
  }

  /* ---------- extras: a cat and a robot vacuum ---------- */
  const cat = new THREE.Group(); scene.add(cat);
  box(cat, 0.2, 0.2, 0.5, 0xe08a3c, 0, 0.26, 0); box(cat, 0.22, 0.2, 0.2, 0xe08a3c, 0, 0.4, 0.3);
  box(cat, 0.06, 0.08, 0.04, 0xe08a3c, -0.07, 0.53, 0.32); box(cat, 0.06, 0.08, 0.04, 0xe08a3c, 0.07, 0.53, 0.32);
  const tail = box(cat, 0.06, 0.34, 0.06, 0xc97428, 0, 0.45, -0.27);
  [[-0.07, 0.17], [0.07, 0.17], [-0.07, -0.17], [0.07, -0.17]].forEach(([x, z]) => box(cat, 0.06, 0.16, 0.06, 0xc97428, x, 0.08, z));
  const vac = new THREE.Group(); scene.add(vac);
  cyl(vac, 0.26, 0.09, 0x30344a, 0, 0.07, 0); cyl(vac, 0.07, 0.03, 0x35c486, 0, 0.13, 0.1, { emissive: 0x35c486, emissiveIntensity: 1 });
  if (theme === "adventure") {               // the vacuum is a slime here
    const blob = cyl(vac, 0.23, 0.22, 0x58c460, 0, 0.2, 0, { transparent: true, opacity: 0.78, roughness: 0.2 }, 14);
    blob.userData.slime = true; vac.userData.blob = blob;
    box(vac, 0.05, 0.06, 0.02, 0x1d2233, -0.08, 0.24, 0.225); box(vac, 0.05, 0.06, 0.02, 0x1d2233, 0.08, 0.24, 0.225);
  }
  if (theme === "bricks") studs(vac, 0.3, 0.3, 0x30344a, 0, 0.115, -0.05, 0.15);
  const loop = (t, pts) => {            // walk a closed polyline at constant speed; returns position and heading
    let total = 0; const segs = pts.map((p, i) => { const q = pts[(i + 1) % pts.length], len = p.distanceTo(q); total += len; return [p, q, len]; });
    let d = ((t % total) + total) % total;
    for (const [p, q, len] of segs) { if (d <= len) return [p.clone().lerp(q, d / len), Math.atan2(q.x - p.x, q.z - p.z)]; d -= len; }
    return [pts[0].clone(), 0];
  };
  const CAT_PATH = [V(-9.8, 6.6), V(4.4, 6.6), V(4.4, 2.6), V(-0.8, 2.6), V(-0.8, -2.2), V(-9.8, -2.2), V(-9.8, 2.2), V(-8.6, 2.6), V(-8.6, 6.6)];
  const CAT_AROUND = [V(-9.8, 7.1), V(-5.9, 7.1), V(-5.9, 6.6), ...CAT_PATH.slice(1)];      // around the front desk
  const VAC_PATH = [V(10.4, -2.2), V(-10.2, -2.2), V(-10.2, -1.6), V(10.4, -1.6), V(10.4, 2.2), V(-0.8, 2.2), V(-0.8, 3), V(10.4, 3)];

  /* ---------- animation ---------- */
  const clockT = new THREE.Clock();
  let selected = null, lastWander = 0, visible = true;
  function animatePerson(p, dt, t) {
    const walking = p.path.length > 0;
    if (walking) {
      const target = p.path[0], pos = p.g.position, dir = target.clone().sub(pos), dist = dir.length(), step = 2.3 * dt;
      if (dist <= step) { pos.copy(target); p.path.shift(); }
      else { pos.addScaledVector(dir.normalize(), step); p.face = Math.atan2(dir.x, dir.z); }
      if (!p.path.length) p.face = p.place.face || 0;
    }
    let dr = p.face - p.g.rotation.y; dr = Math.atan2(Math.sin(dr), Math.cos(dr)); p.g.rotation.y += dr * Math.min(1, dt * 10);
    const atDesk = !walking && p.place && !BREAK.includes(p.place), sit = !walking && p.place && (atDesk || p.place.sit);
    const s = t * 9 + p.phase, target = { y: 0, ll: 0, lr: 0, al: 0, ar: 0, az: 0, head: 0, bob: 0 };
    if (walking) { target.ll = Math.sin(s) * 0.7; target.lr = -target.ll; target.al = -target.ll * 0.8; target.ar = target.ll * 0.8; target.bob = Math.abs(Math.sin(s)) * 0.05; }
    else if (sit) {
      target.y = -0.1; target.ll = target.lr = -Math.PI / 2;
      if (p.state === "working") { target.al = -1.15 + Math.sin(t * 14 + p.phase) * 0.12; target.ar = -1.15 + Math.cos(t * 14 + p.phase) * 0.12; target.bob = Math.sin(t * 7 + p.phase) * 0.012; target.head = Math.sin(t * 0.9 + p.phase) * 0.08; }
      else if (p.state === "blocked") { target.al = -0.3; target.ar = -2.7 + Math.sin(t * 8) * 0.35; target.az = 0.35; target.head = Math.sin(t * 3) * 0.2; }
      else if (p.state === "recent") { target.al = -1.5 + Math.sin(t * 2 + p.phase) * 0.15; target.ar = -1.5 + Math.sin(t * 2 + p.phase) * 0.15; target.head = Math.sin(t * 1.5 + p.phase) * 0.12; }
      else { target.al = target.ar = -0.5; target.head = Math.sin(t * 0.6 + p.phase) * 0.35; }
    } else {
      target.bob = Math.sin(t * 1.6 + p.phase) * 0.012; target.head = Math.sin(t * 0.5 + p.phase) * 0.4;
      if (p.talk && p.talk.speaker === p) { target.al = -0.9 + Math.sin(t * 7 + p.phase) * 0.5; target.bob = Math.abs(Math.sin(t * 6)) * 0.02; }
      if (p.place && p.place.sip && Math.sin(t * 0.7 + p.phase) > 0.55) target.ar = -2.0;
    }
    if (p.talk && !walking) {              // look at the one you talk with
      const o = (p.talk.a === p ? p.talk.b : p.talk.a).g.position, want = Math.atan2(o.x - p.g.position.x, o.z - p.g.position.z) - p.g.rotation.y;
      target.head = Math.max(-1.1, Math.min(1.1, Math.atan2(Math.sin(want), Math.cos(want)))) + (p.talk.speaker === p ? Math.sin(t * 5) * 0.08 : 0);
      if (sit && p.talk.speaker === p) target.ar = -1.3 + Math.sin(t * 7 + p.phase) * 0.4;
    }
    const k = reduceMotion ? 1 : Math.min(1, dt * 12), mix = (a, b) => a + (b - a) * k;
    p.body.position.y = mix(p.body.position.y, target.y + target.bob);
    p.legL.rotation.x = mix(p.legL.rotation.x, target.ll); p.legR.rotation.x = mix(p.legR.rotation.x, target.lr);
    p.armL.rotation.x = mix(p.armL.rotation.x, target.al); p.armR.rotation.x = mix(p.armR.rotation.x, target.ar);
    p.armR.rotation.z = mix(p.armR.rotation.z, target.az);
    p.head.rotation.y = mix(p.head.rotation.y, target.head);
    const pulse = p.state === "working" || p.state === "blocked" ? 0.55 + Math.sin(t * (p.state === "blocked" ? 7 : 3) + p.phase) * 0.35 : 0.5;
    p.ring.material.opacity = p.state === "away" ? 0.25 : pulse; p.ring.scale.setScalar(selected === p.name ? 1.35 : 1);
    if (p.g.userData.bulb) p.g.userData.bulb.material.emissiveIntensity = p.state === "working" ? 0.8 + Math.sin(t * 6) * 0.6 : 0.2;
    const d = desks[p.name];
    if (d) {
      const on = !walking && atDesk && p.state !== "away", color = STATE_COLOR[p.state] || 0;
      d.lap.screenMat.emissive.setHex(on ? 0xbfe3ff : 0x000000);
      d.lap.screenMat.emissiveIntensity = on ? (p.state === "working" ? 0.75 + Math.sin(t * 11 + p.phase) * 0.2 : 0.45) : 0;
      d.lap.logoMat.emissive.setHex(on ? color : 0x000000);
      if (d.lightMat) d.lightMat.emissive.setHex(on ? color : 0x000000);
    }
  }
  /* ---------- small talk: two on a break near each other chat, in made-up words ---------- */
  const SYL = ["blo", "zib", "wap", "nim", "doh", "frel", "sha", "gorn", "mip", "vek", "oobi", "tra", "plim", "zu", "hork", "fi", "bada", "lum", "kwee", "sno"];
  const SIGNS = ["♪", "☕", "?!", "★", "…", "♥", "☀", "!!"];
  const oneOf = list => list[Math.floor(Math.random() * list.length)];
  function babble() {
    if (Math.random() < 0.18) return oneOf(SIGNS);
    const words = Array.from({ length: 1 + Math.floor(Math.random() * 3) }, () => Array.from({ length: 1 + Math.floor(Math.random() * 2.4) }, () => oneOf(SYL)).join(""));
    const text = words.join(" ");
    return text[0].toUpperCase() + text.slice(1) + oneOf(["!", "?", ".", "…", "!", " ♪"]);
  }
  let talks = [], talkCheck = 2;
  const canTalk = p => p.state === "away" && !p.path.length && people.get(p.name) === p;
  function endTalk(c, t) { for (const p of [c.a, c.b]) { p.talk = null; p.bubble.hidden = true; p.quietUntil = t + 10 + Math.random() * 16; } }
  function chatter(t) {
    const on = !reduceMotion && smallTalk();
    talks = talks.filter(c => {
      if (!on || !canTalk(c.a) || !canTalk(c.b) || (c.turns <= 0 && t >= c.next)) { endTalk(c, t); return false; }
      if (t >= c.next) {
        c.speaker = c.speaker === c.a ? c.b : c.a; c.turns--; c.next = t + 1.5 + Math.random() * 1.1;
        const other = c.speaker === c.a ? c.b : c.a;
        other.bubble.hidden = true; c.speaker.bubble.textContent = babble(); c.speaker.bubble.hidden = false;
      }
      return true;
    });
    if (!on || t < talkCheck) return;
    talkCheck = t + 1.2;
    const free = [...people.values()].filter(p => canTalk(p) && !p.talk && (p.quietUntil || 0) < t);
    for (const a of free) for (const b of free) {
      if (a === b || a.talk || b.talk || a.g.position.distanceTo(b.g.position) > 2.4 || Math.random() > 0.5) continue;
      const c = { a, b, speaker: b, turns: 3 + Math.floor(Math.random() * 5), next: t };
      a.talk = b.talk = c; talks.push(c);
    }
  }

  function frame() {
    requestAnimationFrame(frame);
    if (!visible || document.hidden || !container.clientWidth) return;
    const dt = Math.min(clockT.getDelta(), 0.1), t = clockT.elapsedTime;
    view.drift = reduceMotion || drag ? view.drift : Math.sin(t * 0.18) * 0.07;
    aim();
    chatter(t);
    for (const p of people.values()) animatePerson(p, dt, t);
    if (!reduceMotion) flames.forEach((f, i) => { f.emissiveIntensity = 1.2 + Math.sin(t * 9 + i * 2) * 0.35; });
    if (fireflies && !reduceMotion) { fireflies.position.y = Math.sin(t * 0.6) * 0.25; fireflies.rotation.y = t * 0.02; fireflies.material.opacity = 0.6 + Math.sin(t * 2.3) * 0.3; }
    if (vac.userData.blob && !reduceMotion) vac.userData.blob.scale.set(1 + Math.sin(t * 5) * 0.06, 1 - Math.sin(t * 5) * 0.1, 1 + Math.sin(t * 5) * 0.06);
    if (!reduceMotion) {
      const [cp, ch] = loop(t * 0.7, front ? CAT_AROUND : CAT_PATH); cat.position.copy(cp); cat.rotation.y = ch; tail.rotation.x = Math.sin(t * 3) * 0.5 - 0.4;
      const [vp, vh] = loop(t * 0.45 + 11, VAC_PATH); vac.position.copy(vp); vac.rotation.y = vh;
      plants.forEach((l, i) => { l.rotation.z = Math.sin(t * 0.8 + i) * 0.04; });
      if (t - lastWander > 14) {         // now and then someone on a break strolls somewhere else
        lastWander = t;
        const idle = [...people.values()].filter(p => p.state === "away" && !p.path.length);
        if (idle.length) {
          const p = idle[Math.floor(Math.random() * idle.length)], k = freeSpot(p.name + Math.floor(t));
          if (!spotTaken[k]) { spotTaken[p.spot] = null; spotTaken[k] = p.name; p.spot = k; sendTo(p, BREAK[k]); }
        }
      }
    } else { cat.position.set(4.4, 0, 6.6); vac.position.set(10.4, 0, -2.2); }
    const now = new Date();
    hourHand.rotation.z = -((now.getHours() % 12) + now.getMinutes() / 60) * Math.PI / 6; minHand.rotation.z = -now.getMinutes() * Math.PI / 30;
    renderer.render(scene, camera);
    placeTags();
  }

  /* ---------- data ---------- */
  function setText(el, parts) {          // textContent only: names and tickets come from files
    el.replaceChildren(...parts.filter(p => p[1]).map(([tag, text]) => { const n = document.createElement(tag); n.textContent = text; return n; }));
  }
  function says(a) {
    const first = a.now[0];
    if (a.state === "blocked") return "I need you!";
    if (a.state === "working") return first ? `On ${first.ticket}` : "Working";
    if (a.state === "recent") return first ? `Report in: ${first.ticket}${first.status ? " (" + first.status + ")" : ""}` : "Report in";
    if (a.state === "present") return "Standing by";
    return "";
  }
  function update(data) {
    for (const a of data.agents) {
      if (!(a.name in PLACES) && !assign(a.name, a.room)) PLACES[a.name] = null;   // null: no desk left
      let p = people.get(a.name);
      if (!p) {
        p = makeCharacter(a.name, !!a.robot); people.set(a.name, p);
        const el = label("tag person"); tagEls.set(a.name, el);
        el.addEventListener("click", () => onSelect && onSelect(a.name));
        p.bubble = document.createElement("em"); p.bubble.hidden = true;
      }
      if (p.state !== a.state || !p.place) {
        p.state = a.state;
        p.ring.material.color.setHex(STATE_COLOR[a.state]);
        if (a.state === "away" || !PLACES[a.name]) {
          if (p.spot < 0) { p.spot = freeSpot(a.name); spotTaken[p.spot] = a.name; }
          sendTo(p, BREAK[p.spot]);
        } else {
          if (p.spot >= 0) { spotTaken[p.spot] = null; p.spot = -1; }
          sendTo(p, PLACES[a.name]);
        }
      }
      const el = tagEls.get(a.name);
      el.className = "tag person " + a.state + (selected === a.name ? " sel" : "");
      setText(el, [["b", a.name], ["span", says(a)]]);
      el.append(p.bubble);               // the small-talk bubble lives outside the data, so a refresh keeps it
    }
  }
  let front = null, frontFurn = null;
  function setFrontDesk(pm) {            // { id, name, says, state }, or null for no front desk
    if (front && (!pm || front.name !== pm.id)) {
      scene.remove(front.g); front.g.traverse(o => { if (o.geometry) o.geometry.dispose(); });
      people.delete(front.name); tagEls.get(front.name).remove(); tagEls.delete(front.name); delete desks[front.name];
      room.remove(frontFurn.group, frontFurn.chair); front = null;      // removed, not hidden: a hidden desk can still be clicked
    }
    if (!pm) return;
    if (!front) {
      if (!frontFurn) frontFurn = deskAt(FRONT.desk);
      for (const o of [frontFurn.group, frontFurn.chair]) { room.add(o); o.traverse(m => { m.userData.agent = pm.id; }); }
      front = makeCharacter(pm.id, false); people.set(pm.id, front); desks[pm.id] = frontFurn;
      const el = label("tag person"); tagEls.set(pm.id, el); el.addEventListener("click", () => onSelect && onSelect(pm.id));
      sendTo(front, FRONT);
    }
    front.state = pm.state; front.ring.material.color.setHex(STATE_COLOR[pm.state]);
    const el = tagEls.get(pm.id); el.className = "tag person pm " + pm.state;
    setText(el, [["b", pm.name], ["span", pm.says]]);
  }
  function setSelected(name) { selected = name; for (const [n, el] of tagEls) el.classList.toggle("sel", n === name); }

  new ResizeObserver(resize).observe(container);
  resize(); aim(); frame();
  return { update, setFrontDesk, setSelected, resize, setVisible: v => { visible = v; if (v) { clockT.getDelta(); resize(); } } };
}

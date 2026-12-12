import {
  BoxGeometry,
  BufferGeometry,
  CircleGeometry,
  Color,
  CylinderGeometry,
  DirectionalLight,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  HemisphereLight,
  IcosahedronGeometry,
  InstancedMesh,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  PlaneGeometry,
  Raycaster,
  Scene,
  Timer,
  Vector3,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import * as acts from "./acts";
import { TOP } from "./acts";
import { Figure, ICONS, type Action, type FigureLook, type Presence } from "./figure";
import { Particles } from "./particles";
import { Station, type WorkKind } from "./stations";
import { Tag } from "./tags";
import { cardTexture, wordTexture } from "./textures";
import type { StageView } from "./view";

// A topic's room: a paper board seen from above at an angle, with a task board, a ballot box and a
// file tray along its edges. Agents stand on it as figures; what happens in the topic, the stage
// turns into errands: walk to the board and take a card, drop a slip in the box, go and ask.
// There is one stage per topic, however many views show it (view.ts): it moves the figures once a
// frame and then has every view draw it, so they all show the same room.

const W = 10;
const D = 7;

export interface RoomTask {
  id: number;
  status: string;
  claimed_by: string | null;
  created_by: string;
  steps: { id: number; status: string }[];
}

/** Something that moves on its own for a while: a card in flight, a lid, the lights going down. */
interface Tween {
  t: number;
  dur: number;
  run(k: number, dt: number): void;
  done?(): void;
}

// A step no longer to do: how far a task has gone counts these.
const CLOSED_STEPS = new Set(["done", "skipped"]);
const CONFETTI = ["#f2c14e", "#ffffff", "#e85d75", "#4aa3ff", "#3ccf7a"];

interface Palette {
  paper: Color;
  raised: Color;
  sunk: Color;
  rule: Color;
  ink: Color;
}

function palette(): Palette {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string) => new Color(css.getPropertyValue(name).trim() || "#888");
  return { paper: v("--paper"), raised: v("--paper-raised"), sunk: v("--paper-sunk"), rule: v("--rule-strong"), ink: v("--ink") };
}

// Station spots, on the floor's back and left edges.
const BOARD = new Vector3(-2.2, 0, -3.05);
// Against the right edge, its name plate just past it.
const BALLOT = new Vector3(4.35, 0, -2.6);
const TRAY = new Vector3(-4.1, 0, 1.6);
// A wastepaper basket beside the board, for cancelled tasks.
const BIN = new Vector3(0.05, 0, -2.95);
// Where agents work: a table with a laptop along the right edge, a filing cabinet against the back
// wall with its drawers to the room (tall as it is, anywhere nearer the camera it would hide whoever
// works at it), and a table with a pile of papers at the front.
const STATIONS: [WorkKind, Vector3, number][] = [
  ["laptop", new Vector3(4.1, 0, 0.35), 0],
  ["cabinet", new Vector3(1.45, 0, -3.0), Math.PI / 2],
  ["papers", new Vector3(3.15, 0, 2.7), 0],
];
const OPEN_TASKS = new Set(["queued", "in_progress", "blocked", "review"]);
// Far along the camera's line of sight: facing it is facing whoever watches the room.
const TOWARD_VIEWER = new Vector3(90, 0, 127);

export class Stage {
  private readonly scene = new Scene();
  private readonly tags = new Set<Tag>();
  private readonly views = new Set<StageView>();
  private readonly timer = new Timer();
  private raf = 0;
  private readonly figures = new Map<string, Figure>();
  /** Figures on their way out: still drawn, no longer members. */
  private readonly leaving = new Set<Figure>();
  private settled = false;
  private readonly cards = new Map<number, Mesh>();
  private readonly sheets: Mesh[] = [];
  /** Who created each task: a finished task is taken back to them. */
  private readonly creators = new Map<number, string>();
  private readonly mats: {
    tile: MeshStandardMaterial;
    slab: MeshStandardMaterial;
    ink: MeshStandardMaterial;
    paper: MeshStandardMaterial;
    raised: MeshStandardMaterial;
  };
  private readonly board = new Group();
  private readonly ballot = new Group();
  private readonly tray = new Group();
  private readonly tiles: InstancedMesh;
  private readonly owned: { dispose(): void }[] = [];
  private pal: Palette;
  /** Which home each figure has: one that leaves frees its home for the next to come. */
  private readonly homes = new Map<Figure, number>();
  private people = new Set<string>();
  /** Who asked each open question: an answer is brought back to them. */
  private readonly askers = new Map<number, string>();
  /** Each open task's steps and where they stand, for how far its worker has got. */
  private readonly steps = new Map<number, Map<number, string>>();
  /** Cards on their way somewhere: the room's status does not move them meanwhile. */
  private readonly flying = new Set<number>();
  private readonly particles: Particles;
  private readonly tweens: Tween[] = [];
  private readonly hemi: HemisphereLight;
  private readonly sun: DirectionalLight;
  private readonly lid = new Group();
  private closed = false;
  private readonly stations: Station[] = [];
  /** Where each working figure works: a station and one of its spots. */
  private readonly seats = new Map<Figure, { station: Station; spot: number }>();
  private lastGreeting = -Infinity;
  private readonly greeted = new Map<string, number>();

  constructor() {
    this.pal = palette();
    this.particles = new Particles(this.scene);
    const hemi = (this.hemi = new HemisphereLight(0xffffff, 0xb9c1ca, 1.9));
    const sun = (this.sun = new DirectionalLight(0xffffff, 2.2));
    sun.position.set(-4, 10, 6);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    Object.assign(sun.shadow.camera, { left: -7, right: 7, top: 6, bottom: -6, near: 1, far: 30 });
    sun.shadow.radius = 5;
    sun.shadow.bias = -0.0008;
    this.scene.add(hemi, sun);

    this.mats = {
      tile: new MeshStandardMaterial({ roughness: 0.92 }),
      slab: new MeshStandardMaterial({ roughness: 0.9 }),
      ink: new MeshStandardMaterial({ roughness: 0.55 }),
      paper: new MeshStandardMaterial({ roughness: 0.85 }),
      raised: new MeshStandardMaterial({ roughness: 0.8 }),
    };
    this.owned.push(...Object.values(this.mats));

    // The floor: a slab under a grid of slightly raised tiles, the room's squares.
    const slabGeo = this.own(new BoxGeometry(W + 0.5, 0.36, D + 0.5));
    const slab = new Mesh(slabGeo, this.mats.slab);
    slab.position.y = -0.2;
    slab.receiveShadow = true;
    this.scene.add(slab);
    const tileGeo = this.own(new BoxGeometry(0.94, 0.06, 0.94));
    this.tiles = new InstancedMesh(tileGeo, this.mats.tile, W * D);
    this.tiles.receiveShadow = true;
    const m = new Matrix4();
    let i = 0;
    for (let x = 0; x < W; x++) {
      for (let z = 0; z < D; z++) this.tiles.setMatrixAt(i++, m.makeTranslation(x - W / 2 + 0.5, -0.02, z - D / 2 + 0.5));
    }
    this.scene.add(this.tiles);

    this.buildBoard();
    this.buildBallot();
    this.buildTray();
    this.buildBin();
    for (const [kind, at, turn] of STATIONS) {
      const s = new Station(kind, at, turn, this.mats.paper, this.mats.ink);
      this.stations.push(s);
      this.scene.add(s.group);
    }
    this.applyPalette();
    this.raf = requestAnimationFrame(this.frame);
  }

  attach(view: StageView) {
    this.views.add(view);
    view.pick = (ray) => this.figureAt(ray);
  }

  /** The member a ray from the camera meets first, body, legs or what it carries. */
  private figureAt(ray: Raycaster): Figure | undefined {
    const members = [...this.figures.values()];
    const hit = ray.intersectObjects(members.map((f) => f.root), true)[0];
    if (!hit) return undefined;
    let node: Object3D | null = hit.object;
    while (node && !members.some((f) => f.root === node)) node = node.parent;
    return members.find((f) => f.root === node);
  }

  detach(view: StageView) {
    this.views.delete(view);
  }

  private own<T extends { dispose(): void }>(thing: T): T {
    this.owned.push(thing);
    return thing;
  }

  /** A word in the room, in ink: written on the board, or on a station's name plate. */
  private word(text: string, group: Object3D, at: Vector3, size: [number, number]): Mesh {
    const mesh = new Mesh(this.own(new PlaneGeometry(...size)), new MeshStandardMaterial({ roughness: 0.9, transparent: true }));
    mesh.position.copy(at);
    group.add(mesh);
    this.words.push({ mesh, text, size });
    return mesh;
  }

  /**
   * A station's name on a plate outside the floor, past the edge beside it: a slab with rounded
   * corners lying along the edge, square to the grid, its name across the top.
   */
  private plate(text: string, at: Vector3) {
    const plate = new Group();
    const slab = new Mesh(PLATE, this.mats.raised);
    slab.castShadow = slab.receiveShadow = true;
    plate.add(slab);
    const name = this.word(text, plate, new Vector3(0, PLATE_TOP + 0.002, 0), [1.3, 0.46]);
    name.rotation.x = -Math.PI / 2;
    plate.position.copy(at);
    // Along the edge, reading toward the back of the room, its letters' tops to the left.
    plate.rotation.y = Math.PI / 2;
    this.scene.add(plate);
  }

  private readonly words: { mesh: Mesh; text: string; size: [number, number] }[] = [];

  private paintWords() {
    const ink = `#${this.pal.ink.getHexString()}`;
    for (const w of this.words) {
      const mat = w.mesh.material as MeshStandardMaterial;
      mat.map?.dispose();
      mat.map = wordTexture(w.text, ink, ...w.size);
      mat.needsUpdate = true;
    }
  }

  private buildBoard() {
    // A big board: six cards to a row, three rows.
    const frame = new Mesh(this.own(new BoxGeometry(3.6, 1.75, 0.1)), this.mats.ink);
    frame.position.y = 1.4;
    frame.castShadow = true;
    const back = new Mesh(this.own(new BoxGeometry(3.42, 1.57, 0.02)), this.mats.paper);
    back.position.set(0, 1.4, 0.055);
    for (const x of [-1.65, 1.65]) {
      const post = new Mesh(this.own(new BoxGeometry(0.1, 0.5, 0.1)), this.mats.ink);
      post.position.set(x, 0.25, 0);
      post.castShadow = true;
      this.board.add(post);
    }
    this.board.add(frame, back);
    this.board.position.copy(BOARD);
    // Its title at the top, the cards under it.
    this.word("Tasks", this.board, new Vector3(0, 1.98, 0.068), [1.1, 0.3]);
    this.scene.add(this.board);
  }

  private buildBallot() {
    const box = new Mesh(this.own(new BoxGeometry(0.9, 0.75, 0.75)), this.mats.paper);
    box.position.y = 0.375;
    box.castShadow = true;
    // The lid hinges on its back edge, so it can open when a vote is counted.
    const lid = new Mesh(this.own(new BoxGeometry(0.96, 0.06, 0.81)), this.mats.ink);
    lid.position.z = 0.405;
    lid.castShadow = true;
    const slot = new Mesh(this.own(new BoxGeometry(0.5, 0.02, 0.07)), this.own(new MeshBasicMaterial({ color: 0x0b0e12 })));
    slot.position.set(0, 0.035, 0.405);
    this.lid.position.set(0, 0.78, -0.405);
    this.lid.add(lid, slot);
    this.ballot.add(box, this.lid);
    this.ballot.position.copy(BALLOT);
    // Its name on a plate outside the floor, past the right edge beside it.
    this.plate("Votes", new Vector3(PLATE_X, PLATE_Y, BALLOT.z));
    this.scene.add(this.ballot);
  }

  private buildTray() {
    const base = new Mesh(this.own(new BoxGeometry(1.1, 0.1, 0.85)), this.mats.ink);
    base.position.y = 0.05;
    base.castShadow = true;
    base.receiveShadow = true;
    this.tray.add(base);
    this.tray.position.copy(TRAY);
    // Its name on a plate outside the floor, past the left edge beside it.
    this.plate("Files", new Vector3(-PLATE_X, PLATE_Y, TRAY.z));
    this.scene.add(this.tray);
  }

  private buildBin() {
    const bin = new Group();
    const wall = new Mesh(this.own(new CylinderGeometry(0.24, 0.18, 0.46, 24, 1, true)), this.own(new MeshStandardMaterial({ roughness: 0.6, side: DoubleSide })));
    wall.position.y = 0.23;
    wall.castShadow = true;
    const floor = new Mesh(this.own(new CircleGeometry(0.18, 24).rotateX(-Math.PI / 2)), this.mats.ink);
    floor.position.y = 0.02;
    bin.add(wall, floor);
    bin.position.copy(BIN);
    this.binWall = wall.material as MeshStandardMaterial;
    this.scene.add(bin);
  }

  private binWall: MeshStandardMaterial | null = null;

  /** Follows the light and dark themes: the room is made of the windows' paper and ink. */
  applyPalette() {
    this.pal = palette();
    const { paper, raised, sunk, rule, ink } = this.pal;
    this.mats.tile.color.copy(raised);
    this.mats.slab.color.copy(sunk).lerp(rule, 0.5);
    this.mats.ink.color.copy(ink);
    this.mats.paper.color.copy(paper);
    // The name plates stand out from the floor by a shade: lighter than the tiles in the light
    // theme, and in the dark one too.
    this.mats.raised.color.copy(raised).lerp(rule, 0.35);
    this.binWall?.color.copy(ink).lerp(paper, 0.35);
    this.paintWords();
    for (const [id, card] of this.cards) this.paintCard(card, id);
  }

  private readonly frame = (t: number) => {
    this.raf = requestAnimationFrame(this.frame);
    this.timer.update(t);
    // The room stands still while no view shows it: every window minimized, or the tab hidden.
    const showing = [...this.views].filter((v) => v.showing);
    if (!showing.length || document.hidden) return;
    const dt = Math.min(this.timer.getDelta(), 0.1);
    for (const f of this.figures.values()) f.update(dt, t);
    for (const f of this.leaving) f.update(dt, t);
    for (let i = this.tweens.length - 1; i >= 0; i--) {
      const w = this.tweens[i];
      w.t += dt;
      const k = Math.min(1, w.t / w.dur);
      w.run(k, dt);
      if (k >= 1) {
        this.tweens.splice(i, 1);
        w.done?.();
      }
    }
    this.particles.update(dt);
    for (const s of this.stations) {
      const first = s.users.find(Boolean) as Figure | undefined;
      s.update(t, dt, first ? first.color : null);
    }
    this.greetings(t);
    for (const v of showing) v.render(this.scene, this.tags);
  };

  private tween(dur: number, run: (k: number, dt: number) => void, done?: () => void) {
    this.tweens.push({ t: 0, dur, run, done });
  }

  /** Runs `fn` after `ms` of the room's own time, which stops while nobody watches it. */
  private after(ms: number, fn: () => void) {
    this.tween(ms / 1000, () => {}, fn);
  }

  /**
   * Two agents strolling about who run into each other stop for a high five, now and then: one pair
   * at a time in the room, and the same two not again for a while.
   */
  private greetings(now: number) {
    if (now - this.lastGreeting < 30_000) return;
    const free = [...this.figures.values()].filter((f) => f.free);
    for (let i = 0; i < free.length; i++) {
      for (let j = i + 1; j < free.length; j++) {
        const [a, b] = [free[i], free[j]];
        if (a.position.distanceTo(b.position) > 1.5) continue;
        const pair = [a.id, b.id].sort().join(" ");
        if (now - (this.greeted.get(pair) ?? -Infinity) < 120_000) continue;
        this.lastGreeting = now;
        this.greeted.set(pair, now);
        a.clear();
        b.clear();
        a.do({ kind: "face", at: b.position.clone() }, { kind: "act", make: acts.highFive });
        b.do({ kind: "face", at: a.position.clone() }, { kind: "act", make: acts.highFive });
        const mid = a.position.clone().add(b.position).multiplyScalar(0.5).setY(TOP + 0.45);
        this.after(450, () => this.burst(mid, 14, ["#f2c14e", "#ffffff"], 1.6, 2, 0.6));
        return;
      }
    }
  }

  /** A burst of specks from a point: sparks, confetti, a firework. */
  private burst(at: Vector3, count: number, colors: string[], speed: number, gravity: number, life: number, spin = 0, geometry: BufferGeometry = SPARK) {
    for (let i = 0; i < count; i++) {
      const dir = new Vector3(Math.random() - 0.5, Math.random() - 0.3, Math.random() - 0.5).normalize();
      this.particles.spawn({
        geometry,
        color: colors[i % colors.length],
        at: at.clone(),
        velocity: dir.multiplyScalar(speed * (0.6 + Math.random() * 0.6)),
        life: life * (0.8 + Math.random() * 0.4),
        gravity,
        spin,
      });
    }
  }

  /** The topic is closed: the lights go down, as in a shop at closing time. */
  setClosed(closed: boolean) {
    if (closed === this.closed) return;
    this.closed = closed;
    const dim = closed ? 0.45 : 1;
    this.hemi.intensity = 1.9 * dim;
    this.sun.intensity = 2.2 * dim;
  }

  // Figures ---------------------------------------------------------------------------------------

  private freeSpot(near: Vector3, radius: number, me?: Figure): Vector3 | null {
    for (let tries = 0; tries < 12; tries++) {
      const x = Math.round(near.x + (Math.random() * 2 - 1) * radius - 0.5) + 0.5;
      const z = Math.round(near.z + (Math.random() * 2 - 1) * radius - 0.5) + 0.5;
      if (Math.abs(x) > W / 2 - 0.5 || Math.abs(z) > D / 2 - 0.5) continue;
      if (z < -1.5 && Math.abs(x - BOARD.x) < 2.3) continue;
      if (Math.hypot(x - BALLOT.x, z - BALLOT.z) < 1.1 || Math.hypot(x - TRAY.x, z - TRAY.z) < 1.1) continue;
      if (STATIONS.some(([, at]) => Math.hypot(x - at.x, z - at.z) < 1.1)) continue;
      const spot = new Vector3(x, 0, z);
      if ([...this.figures.values()].some((f) => f !== me && f.spot.distanceTo(spot) < 0.9)) continue;
      return spot;
    }
    return null;
  }

  /** Puts each agent on the floor, in the middle. People are not in the room: they watch it. */
  setMembers(looks: FigureLook[], people: string[]) {
    this.people = new Set(people);
    const ids = new Set(looks.map((l) => l.id));
    for (const [id, f] of this.figures) {
      if (!ids.has(id)) this.leave(id, f);
    }
    for (const look of looks) {
      if (this.figures.has(look.id)) continue;
      const f = new Figure(look, (me) => this.freeSpot(me.home, 1.6, me), this.tags, this.particles);
      const taken = new Set(this.homes.values());
      let slot = 0;
      while (taken.has(slot)) slot++;
      this.homes.set(f, slot);
      f.home.copy(this.agentHome(slot));
      f.position.copy(f.home);
      f.root.rotation.y = 0;
      this.figures.set(look.id, f);
      this.scene.add(f.root);
      // Those there when the room opens are standing in it already; who is added later comes in.
      if (this.settled) f.enter();
    }
    this.settled = true;
  }

  // Agents stand in two staggered rows across the middle.
  private agentHome(n: number): Vector3 {
    // Left of the work corner: five to a row, the second row set between the first.
    const row = Math.floor(n / 5) % 2;
    const col = n % 5;
    return new Vector3(-3 + col * 1.25 + row * 0.62, 0, -0.2 + row * 1.5 + (col % 2) * 0.35);
  }

  /**
   * Where an agent goes to deal with someone: next to another agent, or, for a person, to the front
   * edge of the room, facing whoever is watching it.
   */
  private visit(f: Figure, who: string | null | undefined): Action[] {
    const other = who ? this.figures.get(who) : undefined;
    if (other && other !== f) return [{ kind: "walk", to: this.near(other.position, f) }, { kind: "face", at: other.position }];
    if (who && this.people.has(who)) {
      const x = Math.max(-3.5, Math.min(3.5, f.home.x + (this.indexOf(f) % 3 - 1) * 0.5));
      return [{ kind: "walk", to: new Vector3(x, 0, D / 2 - 0.7) }, { kind: "face", at: TOWARD_VIEWER }];
    }
    return [];
  }

  /** The agent who holds a task's card, if any: the one working on it. */
  private holder(taskId: number): Figure | undefined {
    const card = this.cards.get(taskId);
    return [...this.figures.values()].find((g) => card && card.parent === g.hold);
  }

  setPresence(id: string, presence: Presence) {
    this.figures.get(id)?.setPresence(presence);
  }

  /** Someone taken off the topic leaves by one of the figure's exits; it is no longer a member meanwhile. */
  private leave(id: string, f: Figure) {
    this.work(f, null);
    this.figures.delete(id);
    this.homes.delete(f);
    this.leaving.add(f);
    // Running off, it makes for the nearest open edge: left, right or front (the board is at the back).
    const p = f.position;
    const edges: [number, Vector3][] = [
      [p.x + W / 2, new Vector3(-W / 2 - 2.5, 0, p.z)],
      [W / 2 - p.x, new Vector3(W / 2 + 2.5, 0, p.z)],
      [D / 2 - p.z, new Vector3(p.x, 0, D / 2 + 2.5)],
    ];
    const [, runTo] = edges.sort(([a], [b]) => a - b)[0];
    const offFloor = (q: Vector3) => Math.abs(q.x) > W / 2 + 0.25 || Math.abs(q.z) > D / 2 + 0.25;
    f.exit(runTo, offFloor, () => {
      this.leaving.delete(f);
      this.scene.remove(f.root);
      f.dispose();
    });
  }

  private near(target: Vector3, f: Figure, gap = 0.95): Vector3 {
    // A step short of the target, on the side the figure comes from, a little apart from the others.
    const dir = new Vector3().subVectors(f.position, target).setY(0);
    if (dir.lengthSq() < 1e-4) dir.set(0, 0, 1);
    dir.normalize().multiplyScalar(gap);
    const jitter = (this.indexOf(f) % 3 - 1) * 0.35;
    return target.clone().add(dir).add(new Vector3(-dir.z, 0, dir.x).normalize().multiplyScalar(jitter));
  }

  private indexOf(f: Figure): number {
    return [...this.figures.values()].indexOf(f);
  }

  private stationFront(station: Vector3, f: Figure, depth = 1.05): Vector3 {
    // Side by side before it, kept on the floor for a station near an edge.
    const spread = (this.indexOf(f) % 4) * 0.8 - 1.2;
    const x = Math.max(-W / 2 + 0.45, Math.min(W / 2 - 0.45, station.x + spread));
    return new Vector3(x, 0, station.z + depth);
  }

  // Board, ballot and tray ------------------------------------------------------------------------

  private paintCard(card: Mesh, id: number) {
    const mat = card.material as MeshStandardMaterial;
    mat.map?.dispose();
    mat.map = cardTexture(id, `#${this.pal.raised.getHexString()}`, `#${this.pal.ink.getHexString()}`);
    mat.needsUpdate = true;
  }

  private cardMesh(id: number): Mesh {
    let card = this.cards.get(id);
    if (!card) {
      card = new Mesh(CARD, new MeshStandardMaterial({ roughness: 0.8 }));
      card.castShadow = true;
      this.paintCard(card, id);
      this.cards.set(id, card);
    }
    return card;
  }

  private pinCard(id: number) {
    this.board.add(this.cardMesh(id));
    this.layoutBoard();
  }

  /** The cards on the board in task order, six to a row, each a little askew. */
  private layoutBoard() {
    const pinned = [...this.cards.entries()].filter(([, c]) => c.parent === this.board).sort(([a], [b]) => a - b);
    pinned.forEach(([id, card], slot) => {
      card.position.set(-1.35 + (slot % 6) * 0.54, 1.62 - Math.floor(slot / 6) * 0.41, 0.09);
      card.rotation.set(0, 0, ((id * 37) % 7 - 3) * 0.03);
    });
  }

  private takeCard(id: number, f: Figure) {
    const card = this.cardMesh(id);
    card.position.set(0, 0, 0);
    card.rotation.set(-0.35, 0, 0);
    f.hold.add(card);
    this.layoutBoard();
  }

  private dropCard(id: number) {
    const card = this.cards.get(id);
    if (!card) return;
    card.parent?.remove(card);
    (card.material as MeshStandardMaterial).map?.dispose();
    (card.material as MeshStandardMaterial).dispose();
    this.cards.delete(id);
    this.layoutBoard();
  }

  private stackSheet() {
    const sheet = new Mesh(SHEET, this.mats.paper);
    const n = this.sheets.length;
    sheet.position.set(((n * 13) % 5 - 2) * 0.03, 0.12 + n * 0.035, ((n * 7) % 5 - 2) * 0.03);
    sheet.rotation.y = ((n * 29) % 9 - 4) * 0.06;
    sheet.castShadow = true;
    this.tray.add(sheet);
    this.sheets.push(sheet);
  }

  private unstackSheet() {
    this.sheets.pop()?.removeFromParent();
  }

  private slip() {
    // A slip drops into the box's slot.
    const s = new Mesh(SLIP, this.mats.paper);
    s.position.set(0, 1.25, 0);
    this.ballot.add(s);
    this.tween(0.42, (k) => (s.position.y = 1.25 - k * 0.5), () => s.removeFromParent());
  }

  /**
   * Sends a card flying from wherever it is to a point in the room, in an arc, turning as it goes;
   * while it flies, the room's status leaves it alone.
   */
  private flyCard(id: number, to: Vector3, opts: { dur: number; arc: number; flat?: boolean }, done: () => void) {
    const card = this.cards.get(id);
    if (!card) return done();
    this.flying.add(id);
    this.scene.attach(card);
    const from = card.position.clone();
    const spin = card.rotation.clone();
    this.tween(
      opts.dur,
      (k) => {
        card.position.lerpVectors(from, to, k);
        card.position.y += opts.arc * 4 * k * (1 - k);
        if (opts.flat) card.rotation.set(spin.x + (-Math.PI / 2 - spin.x) * k, spin.y, spin.z + k * 2.5);
        else card.rotation.set(spin.x, spin.y + k * Math.PI * 2, spin.z);
      },
      () => {
        this.flying.delete(id);
        done();
      },
    );
  }

  /** A card goes back to the board, flying. */
  private cardHome(id: number) {
    const top = this.board.localToWorld(new Vector3(0, 1.5, 0.12));
    this.flyCard(id, top, { dur: 0.8, arc: 1 }, () => this.pinCard(id));
  }

  /** A cancelled task: its card is crumpled into a ball and goes in the bin. */
  private binCard(id: number) {
    const card = this.cards.get(id);
    if (!card) return;
    this.flying.add(id);
    const ball = new Mesh(BALL, this.mats.paper);
    ball.castShadow = true;
    card.getWorldPosition(ball.position);
    ball.scale.setScalar(0.01);
    this.scene.add(ball);
    const from = ball.position.clone();
    const to = BIN.clone().setY(0.35);
    // First it crumples where it is, then it is thrown.
    this.tween(
      0.45,
      (k) => {
        card.scale.set(1 - k, 1 - k * 0.8, 1);
        ball.scale.setScalar(Math.max(0.01, k));
      },
      () => {
        this.flying.delete(id);
        this.dropCard(id);
        this.tween(
          0.9,
          (k) => {
            ball.position.lerpVectors(from, to, k);
            ball.position.y += 1.4 * 4 * k * (1 - k);
            ball.rotation.set(k * 9, k * 5, 0);
          },
          () => {
            this.tween(0.25, (k) => (ball.position.y = 0.35 - 0.25 * k), () => ball.removeFromParent());
          },
        );
      },
    );
  }

  /**
   * A figure starts or stops working. Starting, it takes a spot: at a station nobody uses if there is
   * one, picked by chance; otherwise beside someone, at the least crowded. With every spot taken it
   * works where it stands.
   */
  private work(f: Figure, progress: number | null) {
    const seat = this.seats.get(f);
    if (progress === null) {
      if (seat) seat.station.users[seat.spot] = null;
      this.seats.delete(f);
      f.setWork(null);
      return;
    }
    if (!seat) {
      const open = this.stations.filter((s) => s.free() !== null);
      const fewest = Math.min(...open.map((s) => s.taken));
      const choice = open.filter((s) => s.taken === fewest);
      const station = choice[Math.floor(Math.random() * choice.length)];
      if (station) {
        const spot = station.free()!;
        station.users[spot] = f;
        this.seats.set(f, { station, spot });
      }
    }
    const now = this.seats.get(f);
    f.setWork(progress, now ? now.station.spots[now.spot] : null);
  }

  /** How far a task has got: the share of its steps no longer to do. */
  private progress(id: number): number {
    const steps = [...(this.steps.get(id)?.values() ?? [])];
    return steps.length ? steps.filter((s) => CLOSED_STEPS.has(s)).length / steps.length : 0;
  }

  /** The room as the topic stands now: cards on the board or in hands, sheets in the tray, who works. */
  setState(tasks: RoomTask[], files: number, questions: { id: number; from: string }[]) {
    for (const q of questions) this.askers.set(q.id, q.from);
    const work = new Map<Figure, RoomTask>();
    for (const t of tasks) {
      this.creators.set(t.id, t.created_by);
      this.steps.set(t.id, new Map(t.steps.map((s) => [s.id, s.status])));
      if (this.flying.has(t.id)) continue;
      if (!OPEN_TASKS.has(t.status)) {
        if (this.cards.has(t.id)) this.dropCard(t.id);
        continue;
      }
      const holder = t.claimed_by ? this.figures.get(t.claimed_by) : undefined;
      const card = this.cards.get(t.id);
      if (holder && card?.parent !== holder.hold) this.takeCard(t.id, holder);
      else if (!holder && card?.parent !== this.board) this.pinCard(t.id);
      if (holder) work.set(holder, t);
    }
    // Who works on a task goes to a station, with its progress under its name; who is stuck gets a cloud.
    for (const f of this.figures.values()) {
      const t = work.get(f);
      this.work(f, t && t.status === "in_progress" ? this.progress(t.id) : null);
      f.setBlocked(t?.status === "blocked");
    }
    while (this.sheets.length < Math.min(files, 9)) this.stackSheet();
    while (this.sheets.length > Math.min(files, 9)) this.unstackSheet();
  }

  // Events ----------------------------------------------------------------------------------------

  /**
   * Acts out one event from the topic. An agent acts it out itself; what a person does shows in what
   * it changes: a card on the board, a sheet in the tray, an agent turning round to hear them.
   */
  play(type: string, actor: string, d: Record<string, any>) {
    const f = this.figures.get(actor);
    const hear = (g: Figure | undefined, icon: string, text?: string, tone: "info" | "ok" | "warn" | "bad" = "info") =>
      g?.do({ kind: "face", at: TOWARD_VIEWER }, { kind: "say", icon, text, tone, ms: 3200 });
    switch (type) {
      case "note": {
        const to: string[] = d.mentions ?? [];
        const target = to.length ? this.figures.get(to[0]) : undefined;
        if (f && target && target !== f) {
          // To another agent: a paper plane, thrown across the room.
          f.do({ kind: "face", at: target.position.clone() }, { kind: "call", fn: () => this.throwPlane(f, target) }, { kind: "hop" });
        } else if (f) {
          const trip = this.visit(f, to[0]);
          f.do(...trip, { kind: "say", icon: "note" }, { kind: "wait", ms: 700 });
          if (trip.length) f.do({ kind: "walk", to: f.home });
        } else {
          for (const id of to) hear(this.figures.get(id), "note");
        }
        break;
      }
      case "task.created":
        this.creators.set(d.task_id, actor);
        f?.do(
          { kind: "walk", to: this.stationFront(BOARD, f) },
          { kind: "face", at: BOARD },
          { kind: "call", fn: () => this.pinCard(d.task_id) },
          { kind: "say", icon: "task", text: `#${d.task_id}`, tone: "info" },
          { kind: "wait", ms: 500 },
          { kind: "walk", to: f.home },
        );
        if (!f) this.pinCard(d.task_id);
        break;
      case "task.claimed":
        f?.do(
          { kind: "walk", to: this.stationFront(BOARD, f) },
          { kind: "face", at: BOARD },
          { kind: "call", fn: () => this.takeCard(d.task_id, f) },
          { kind: "say", icon: "task", text: `#${d.task_id}`, tone: "info" },
          { kind: "hop" },
        );
        // From the board it goes straight to a station.
        if (f) this.work(f, this.progress(d.task_id));
        break;
      case "task.progress": {
        // The steps it reports fill its bar; stuck, it gets its cloud.
        const steps = this.steps.get(d.task_id);
        for (const s of d.steps ?? []) steps?.set(s.id, s.status);
        const blocked = d.status === "blocked";
        const done = [...(steps?.values() ?? [])].filter((s) => CLOSED_STEPS.has(s)).length;
        f?.setBlocked(blocked);
        if (f) this.work(f, blocked ? null : this.progress(d.task_id));
        f?.do({ kind: "say", icon: blocked ? "no" : "done", text: `#${d.task_id} ${done}/${steps?.size ?? "?"}`, tone: blocked ? "warn" : "ok" });
        break;
      }
      case "task.review_requested":
        // The work goes back to whoever asked for it.
        f?.do(
          ...this.visit(f, this.creators.get(d.task_id)),
          { kind: "say", icon: "task", text: `#${d.task_id} ready`, tone: "warn", ms: 3200 },
          { kind: "wait", ms: 1100 },
          { kind: "walk", to: f.home },
        );
        break;
      case "task.reviewed": {
        const worker = this.holder(d.task_id);
        f?.do({ kind: "say", icon: d.accepted ? "done" : "back", text: `#${d.task_id}`, tone: d.accepted ? "ok" : "warn" });
        if (worker && worker !== f) hear(worker, d.accepted ? "done" : "back", `#${d.task_id}`, d.accepted ? "ok" : "warn");
        if (d.accepted) {
          // Confetti in its own color, two hops, and the card is done with.
          worker?.do({ kind: "hop", times: 2 });
          if (worker) {
            const top = worker.position.clone().setY(TOP + 0.5);
            const c = `#${worker.color.getHexString()}`;
            this.burst(top, 46, [c, c, ...CONFETTI], 3.4, 5, 1.8, 1.4, CONFETTI_PIECE);
          }
          this.after(900, () => this.dropCard(d.task_id));
        } else {
          // Sent back: the card jumps off its head and lands again; it hangs its head, and goes on.
          worker?.do({ kind: "act", make: acts.sulk });
        }
        break;
      }
      case "task.cancelled":
        f?.do({ kind: "say", icon: "no", text: `#${d.task_id}`, tone: "bad" });
        this.binCard(d.task_id);
        break;
      case "task.lease_expired": {
        // Its time ran out: it nods off on its feet, the card slips and goes back to the board.
        const sleeper = this.figures.get(d.was_claimed_by);
        sleeper?.do({ kind: "say", icon: "", text: "zzz", ms: 2200 }, { kind: "act", make: acts.nodOff });
        if (!this.cards.has(d.task_id)) break;
        this.flying.add(d.task_id);
        this.after(sleeper ? 1100 : 0, () => {
          const at = (sleeper?.position ?? BOARD).clone().add(new Vector3(0.45, 0.03, 0.35));
          this.flyCard(d.task_id, at, { dur: 0.55, arc: 0.3, flat: true }, () => {
            this.flying.add(d.task_id);
            this.after(600, () => {
              this.flying.delete(d.task_id);
              this.cardHome(d.task_id);
            });
          });
        });
        break;
      }
      case "question.asked": {
        this.askers.set(d.question_id, actor);
        if (f) {
          const trip = this.visit(f, d.to);
          f.do(...trip, { kind: "say", icon: "question", tone: "warn", ms: 3600 }, { kind: "wait", ms: 1200 });
          if (trip.length) f.do({ kind: "walk", to: f.home });
        } else {
          hear(this.figures.get(d.to), "question", undefined, "warn");
        }
        break;
      }
      case "question.answered": {
        // The answer reaches whoever asked; an agent answering says it itself.
        const answer = String(d.answer ?? "");
        f?.do({ kind: "say", icon: "answer", text: answer, tone: "ok", ms: 3200 });
        const asker = this.figures.get(this.askers.get(d.question_id) ?? "");
        if (asker && asker !== f) hear(asker, "answer", answer, "ok");
        asker?.do({ kind: "hop" });
        break;
      }
      case "question.cancelled":
        f?.do({ kind: "say", icon: "no", tone: "bad" });
        break;
      case "proposal.opened":
      case "proposal.voted":
        if (!f) this.slip();
        f?.do(
          { kind: "walk", to: this.stationFront(BALLOT, f, 1.15) },
          { kind: "face", at: BALLOT },
          { kind: "call", fn: () => this.slip() },
          { kind: "say", icon: "vote", text: type === "proposal.voted" ? String(d.option ?? "") : undefined, tone: "info" },
          { kind: "wait", ms: 700 },
          { kind: "walk", to: f.home },
        );
        break;
      case "proposal.closed":
        this.count(d.outcome ?? null, d.votes ?? {});
        break;
      case "file.added":
        f?.do(
          { kind: "walk", to: new Vector3(TRAY.x + 1.05, 0, TRAY.z + (this.indexOf(f) % 3 - 1) * 0.45) },
          { kind: "face", at: TRAY },
          { kind: "call", fn: () => this.stackSheet() },
          { kind: "say", icon: "file", text: String(d.name ?? ""), tone: "info" },
          { kind: "wait", ms: 500 },
          { kind: "walk", to: f.home },
        );
        if (!f) this.stackSheet();
        break;
      case "file.deleted":
        this.unstackSheet();
        break;
      case "approval.requested": {
        // Approving is for people: the agent comes to the front and asks whoever watches.
        const person = [...this.people][0];
        f?.do(
          ...this.visit(f, person),
          { kind: "say", icon: "key", text: `#${d.task_id}`, tone: "warn", ms: 3600 },
          { kind: "wait", ms: 1200 },
          { kind: "walk", to: f.home },
        );
        break;
      }
      case "approval.decided": {
        // Granted, a golden key turns over its head; denied, a door slams in its face.
        const granted = d.status === "granted";
        const worker = this.holder(d.task_id) ?? this.figures.get(d.requested_by);
        hear(worker, granted ? "done" : "no", `#${d.task_id}`, granted ? "ok" : "bad");
        worker?.do({ kind: "act", make: granted ? acts.keyTurn : acts.doorShut });
        break;
      }
      case "effect.recorded":
        // Something with a real effect: a big red button, pressed.
        f?.do({ kind: "say", icon: "effect", text: String(d.action ?? ""), tone: "info", ms: 3000 }, { kind: "act", make: acts.pressButton });
        break;
      case "member.joined":
        f?.do({ kind: "hop" }, { kind: "say", icon: "hello", tone: "info", ms: 1600 });
        break;
      case "member.silent": {
        // Gone quiet: it flickers as it loses its signal, then sleeps.
        const g = this.figures.get(d.participant);
        g?.do({ kind: "say", icon: "signal", tone: "bad", ms: 2200 }, { kind: "act", make: acts.lostSignal });
        break;
      }
      case "topic.closed":
        this.closingTime();
        break;
    }
  }

  /** A vote is counted: the lid opens, the winning slip floats up, and who voted for it jumps. */
  private count(outcome: string | null, votes: Record<string, string>) {
    const slip = new Mesh(SLIP, this.mats.paper);
    slip.rotation.set(-0.25, Math.atan2(9, 12.7), 0);
    slip.position.set(0, 0.7, 0);
    this.ballot.add(slip);
    const anchor = new Object3D();
    anchor.position.y = 0.2;
    slip.add(anchor);
    const tag = new Tag(
      anchor,
      `room-bubble ${outcome ? "ok" : "warn"}`,
      (el) => {
        el.insertAdjacentHTML("beforeend", ICONS.vote);
        el.append(Object.assign(document.createElement("span"), { textContent: outcome ?? "No decision" }));
      },
      [0.5, 1],
      true,
    );
    tag.visible = false;
    this.tags.add(tag);
    for (const g of this.figures.values()) if (g.presence !== "asleep") g.do({ kind: "face", at: BALLOT });
    this.tween(
      4.2,
      (k) => {
        const open = Math.min(1, k / 0.1) * (1 - Math.max(0, (k - 0.85) / 0.15));
        this.lid.rotation.x = -1.15 * open;
        const rise = Math.min(1, Math.max(0, (k - 0.08) / 0.2));
        slip.position.y = 0.7 + 1.15 * (1 - (1 - rise) * (1 - rise)) + Math.sin(k * 20) * 0.03 * rise;
        slip.visible = k < 0.86;
        tag.visible = rise > 0.5 && k < 0.86;
      },
      () => {
        this.lid.rotation.x = 0;
        this.tags.delete(tag);
        slip.removeFromParent();
      },
    );
    if (outcome) {
      this.after(1100, () => {
        for (const [who, option] of Object.entries(votes)) if (option === outcome) this.figures.get(who)?.do({ kind: "hop", times: 2 });
      });
    }
  }

  /** The topic closes: fireworks over the room, everyone waves at whoever watches, and the lights go down. */
  private closingTime() {
    for (const g of this.figures.values()) {
      if (g.presence === "asleep") continue;
      g.clear();
      g.do({ kind: "face", at: TOWARD_VIEWER }, { kind: "act", make: acts.wave });
    }
    for (let i = 0; i < 6; i++) {
      this.after(i * 420 + Math.random() * 200, () => {
        const from = new Vector3((Math.random() - 0.5) * 7, 0.2, (Math.random() - 0.5) * 4);
        const top = from.clone().setY(3.4 + Math.random() * 1.2);
        const trail = new Mesh(SPARK, this.mats.paper);
        trail.position.copy(from);
        this.scene.add(trail);
        this.tween(
          0.55,
          (k) => {
            trail.position.lerpVectors(from, top, 1 - (1 - k) * (1 - k));
            this.particles.spawn({ geometry: SPARK, color: "#f2c14e", at: trail.position.clone(), velocity: new Vector3(0, -0.4, 0), life: 0.35, opacity: 0.7 });
          },
          () => {
            trail.removeFromParent();
            const hue = CONFETTI[i % CONFETTI.length];
            this.burst(top, 40, [hue, "#ffffff", hue], 2.6, 2.2, 1.3);
          },
        );
      });
    }
    this.closed = true;
    const [hemi, sun] = [this.hemi.intensity, this.sun.intensity];
    this.after(2600, () =>
      this.tween(2.2, (k) => {
        const dim = 1 - 0.55 * k;
        this.hemi.intensity = hemi * dim;
        this.sun.intensity = sun * dim;
      }),
    );
  }

  /** A note for another agent: a paper plane flies across the room and hits it on the head. */
  private throwPlane(from: Figure, to: Figure) {
    // Folded from paper of the thrower's color, a shade lighter, so it shows on the floor.
    const paper = new MeshStandardMaterial({ color: from.color.clone().lerp(new Color(0xffffff), 0.35), roughness: 0.7, side: DoubleSide });
    const plane = new Mesh(PLANE, paper);
    plane.scale.setScalar(1.6);
    plane.castShadow = true;
    const start = from.position.clone().setY(TOP + 0.25);
    const end = to.position.clone().setY(TOP + 0.05);
    const arc = 0.9 + start.distanceTo(end) * 0.12;
    plane.position.copy(start);
    this.scene.add(plane);
    const next = new Vector3();
    const at = (k: number, v: Vector3) => v.lerpVectors(start, end, k).setY(v.y + arc * 4 * k * (1 - k));
    this.tween(
      1 + start.distanceTo(end) * 0.16,
      (k) => {
        at(k, plane.position);
        if (k < 0.98) plane.lookAt(at(k + 0.02, next));
      },
      () => {
        to.do({ kind: "act", make: acts.jolt }, { kind: "say", icon: "note", tone: "info", ms: 2200 });
        // It drops to the floor and is gone.
        const fallFrom = plane.position.clone();
        this.tween(
          0.6,
          (k) => {
            plane.position.set(fallFrom.x + k * 0.3, fallFrom.y - (fallFrom.y - 0.05) * k * k, fallFrom.z + k * 0.2);
            plane.rotation.z += 0.2;
          },
          () => {
            plane.removeFromParent();
            paper.dispose();
          },
        );
      },
    );
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.views.clear();
    this.tweens.length = 0;
    this.particles.clear();
    for (const s of this.stations) s.dispose();
    for (const w of this.words) {
      const mat = w.mesh.material as MeshStandardMaterial;
      mat.map?.dispose();
      mat.dispose();
    }
    for (const f of [...this.figures.values(), ...this.leaving]) f.dispose();
    this.figures.clear();
    this.leaving.clear();
    for (const id of [...this.cards.keys()]) this.dropCard(id);
    for (const thing of this.owned) thing.dispose();
    this.tiles.dispose();
    this.tags.clear();
  }
}

const CARD = new BoxGeometry(0.46, 0.34, 0.02);
const SHEET = new BoxGeometry(0.62, 0.03, 0.8);
const SLIP = new PlaneGeometry(0.3, 0.2);
// A name plate: a slab with rounded corners, its long side along the floor's edge. It lies outside
// the floor, its top level with the tiles'.
const PLATE = new RoundedBoxGeometry(1.5, 0.1, 0.62, 4, 0.045);
const PLATE_TOP = 0.05;
const PLATE_Y = 0.01 - PLATE_TOP;
const PLATE_X = W / 2 + 0.25 + 0.31 + 0.15;
const SPARK = new BoxGeometry(0.07, 0.07, 0.07);
const CONFETTI_PIECE = new PlaneGeometry(0.16, 0.1);
// A cancelled card, crumpled.
const BALL = new IcosahedronGeometry(0.15, 0);
// A paper plane: a dart with its nose along +z, two wings and a keel.
const PLANE = (() => {
  const g = new BufferGeometry();
  const nose = [0, 0, 0.26];
  const left = [-0.17, 0.02, -0.13];
  const right = [0.17, 0.02, -0.13];
  const keel = [0, -0.06, -0.13];
  g.setAttribute("position", new Float32BufferAttribute([...nose, ...left, ...keel, ...nose, ...keel, ...right], 3));
  g.computeVertexNormals();
  return g;
})();

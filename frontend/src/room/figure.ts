import {
  BoxGeometry,
  Color,
  DoubleSide,
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Object3D,
  PlaneGeometry,
  Shape,
  ShapeGeometry,
  SphereGeometry,
  Vector3,
  type Material,
  type Texture,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import * as acts from "./acts";
import { BODY, DEPTH, LEG, TOP, type Act, type Rig } from "./acts";
import type { BitOptions, Particles } from "./particles";
import type { WorkKind, WorkSpot } from "./stations";
import { Tag } from "./tags";
import { sigilTexture } from "./textures";

// An agent in the room: its avatar stood up on two legs, the rounded tile in its own color with its
// sigil on both faces, as in the dock. A figure works through a queue of actions (walk somewhere,
// say something, hop), and between them it idles: it wanders when it listens, stands when it is
// only connected, and sleeps when gone, in one of a few ways. Coming in, going out and waking up are
// acts (acts.ts), each drawn by chance from a few.

export type Presence = "listening" | "awake" | "asleep";
export type Tone = "info" | "ok" | "warn" | "bad";

export type Action =
  | { kind: "walk"; to: Vector3 }
  | { kind: "face"; at: Vector3 }
  | { kind: "say"; icon: string; text?: string; tone?: Tone; ms?: number }
  | { kind: "hop"; times?: number }
  | { kind: "wait"; ms: number }
  | { kind: "call"; fn: () => void }
  | { kind: "act"; make: (r: Rig) => Act };

// The camera looks from the front right (view.ts); this is the turn that faces it.
const FACING_CAMERA = Math.atan2(9, 12.7);
// Far along the camera's line of sight: facing it is facing whoever watches the room.
const VIEWER = new Vector3(90, 0, 127);
// How long a figure's name stays after it stops, in ms.
const NAME_LINGER = 1500;
const SPEED = 1.7;
// A queue this long means events arrive faster than they can be acted: walks are skipped.
const HURRY_AT = 4;

// The bubbles' icons are drawn here, never taken from an event, so they go in as markup; the text
// that comes with them, which can come from a participant, goes in as text.
export const ICONS: Record<string, string> = {
  signal:
    '<svg viewBox="0 0 16 16"><path d="M2.5 6.5a8 8 0 0 1 11 0M4.8 9a4.6 4.6 0 0 1 6.4 0" fill="none"/><circle cx="8" cy="11.8" r="1"/><path d="M2.5 2.5l11 11" fill="none"/></svg>',
  note: '<svg viewBox="0 0 16 16"><circle cx="4" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="12" cy="8" r="1.4"/></svg>',
  question: '<svg viewBox="0 0 16 16"><path d="M5.6 5.6a2.5 2.5 0 1 1 3.4 2.3c-.7.3-1 .8-1 1.5v.5" fill="none"/><circle cx="8" cy="12.6" r="1"/></svg>',
  answer: '<svg viewBox="0 0 16 16"><path d="M8 3v6.2" fill="none"/><circle cx="8" cy="12.6" r="1"/></svg>',
  vote: '<svg viewBox="0 0 16 16"><rect x="2.5" y="7" width="11" height="6.5" rx="1" fill="none"/><path d="M5.5 7V2.5h5V7M7 4.8l.9.9L9.5 4" fill="none"/></svg>',
  task: '<svg viewBox="0 0 16 16"><rect x="3" y="2.5" width="10" height="11" rx="1.2" fill="none"/><path d="M5.5 6h5M5.5 8.5h5M5.5 11h3" fill="none"/></svg>',
  done: '<svg viewBox="0 0 16 16"><path d="M3.5 8.4 6.6 11.3 12.5 4.9" fill="none"/></svg>',
  back: '<svg viewBox="0 0 16 16"><path d="M4 6.5h6a3 3 0 0 1 0 6H7" fill="none"/><path d="M6.5 4 4 6.5 6.5 9" fill="none"/></svg>',
  no: '<svg viewBox="0 0 16 16"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" fill="none"/></svg>',
  file: '<svg viewBox="0 0 16 16"><path d="M4 2.5h5.5L12 5v8.5H4Z" fill="none"/><path d="M9.5 2.5V5H12" fill="none"/></svg>',
  key: '<svg viewBox="0 0 16 16"><circle cx="5.5" cy="10.5" r="2.5" fill="none"/><path d="M7.3 8.7 13 3M11 5l1.5 1.5M9.5 6.5 11 8" fill="none"/></svg>',
  hello: '<svg viewBox="0 0 16 16"><path d="M8 3.5v9M3.5 8h9" fill="none"/></svg>',
  effect: '<svg viewBox="0 0 16 16"><path d="M9 2 4 9h4l-1 5 5-7H8l1-5Z" fill="none"/></svg>',
};

// How it sleeps: on its back, on its side, or sitting down, nodding.
type SleepPose = "back" | "side" | "sit";
const POSES: SleepPose[] = ["back", "side", "sit"];

const pick = <T,>(list: T[]): T => list[Math.floor(Math.random() * list.length)];

interface Bubble {
  tag: Tag;
  until: number;
}

/** A point on a figure for a tag to hang from. */
function anchorAt(parent: Object3D, x: number, y: number): Object3D {
  const a = new Object3D();
  a.position.set(x, y, 0);
  parent.add(a);
  return a;
}

export interface FigureLook {
  id: string;
  name: string;
  color: string;
  seed: string;
}

const geometry = {
  tile: new RoundedBoxGeometry(BODY, BODY, DEPTH, 4, 0.17),
  leg: new BoxGeometry(0.13, LEG, 0.13).translate(0, -LEG / 2, 0),
  face: new PlaneGeometry(BODY, BODY),
  puff: new SphereGeometry(0.2, 14, 10),
  bolt: (() => {
    const s = new Shape();
    s.moveTo(0.03, 0.18);
    s.lineTo(-0.07, 0);
    s.lineTo(0.01, 0);
    s.lineTo(-0.04, -0.2);
    s.lineTo(0.08, 0.04);
    s.lineTo(0, 0.04);
    s.lineTo(0.06, 0.18);
    return new ShapeGeometry(s);
  })(),
  spark: new BoxGeometry(0.05, 0.05, 0.05),
};

/** The grey cloud over a blocked figure, with its lightning. */
function cloud(): Group {
  const g = new Group();
  const grey = new MeshStandardMaterial({ color: 0x8f98a3, roughness: 0.9 });
  for (const [x, y, s] of [[-0.2, 0, 0.9], [0.05, 0.08, 1.15], [0.27, -0.02, 0.85]]) {
    const p = new Mesh(geometry.puff, grey);
    p.position.set(x, y, 0);
    p.scale.setScalar(s);
    g.add(p);
  }
  const bolt = new Mesh(geometry.bolt, new MeshBasicMaterial({ color: 0xf2c230, side: DoubleSide }));
  bolt.position.set(0.02, -0.33, 0.05);
  bolt.visible = false;
  bolt.name = "bolt";
  g.add(bolt);
  return g;
}

export class Figure implements Rig {
  readonly id: string;
  readonly root = new Group();
  home = new Vector3();
  presence: Presence = "awake";
  /** Set while it carries a task card; the stage places the card here. */
  readonly hold = new Group();
  /** The body and legs, which lean, lie down and stretch; the root only moves and turns. */
  readonly tilt = new Group();
  readonly legs: Group[] = [];
  readonly skin: Material[];
  readonly color: Color;

  private readonly bodyMat: MeshStandardMaterial;
  private readonly legMat: MeshStandardMaterial;
  private readonly faceTex: Texture;
  private readonly faceMat: MeshBasicMaterial;
  private readonly label: Tag;
  private readonly zzz: Tag;
  private readonly bubbleAt: Object3D;
  private bubble: Bubble | null = null;

  private queue: Action[] = [];
  private walking: Vector3 | null = null;
  private waitUntil = 0;
  private hopLeft = 0;
  private hopT = 0;
  private stride = 0;
  private heading = 0;
  private sleep = 0;
  private pose: SleepPose = "back";
  private side = 1;
  private dozed = false;
  private nextWander = 0;
  private movedAt = 0;
  private now = 0;

  private act: Act | null = null;
  private actT = 0;
  private readonly props = new Set<Object3D>();
  private leaving: (() => void) | null = null;

  /** Working on a task: between errands it goes to its spot at a station and works there. */
  private working = false;
  private spotAt: WorkSpot | null = null;
  private desk = 0;
  private typed = 0;
  /** Stuck on a task: a cloud hangs over it and it drags its feet. */
  private cloud: Group | null = null;
  private flashAt = 0;
  /** When it was last clicked, for the third poke in a row. */
  private pokes: number[] = [];
  /** Under the pointer, in some view of the room. */
  private hovered = false;
  /** When it last moved or did something: its name shows a while after, then fades. */
  private activeAt = -Infinity;

  constructor(
    look: FigureLook,
    private readonly wanderSpot: (f: Figure) => Vector3 | null,
    private readonly tags: Set<Tag>,
    private readonly particles: Particles,
  ) {
    this.id = look.id;
    this.color = new Color(look.color);
    this.bodyMat = new MeshStandardMaterial({ color: this.color.clone(), roughness: 0.62 });
    this.legMat = new MeshStandardMaterial({ color: this.color.clone().multiplyScalar(0.55), roughness: 0.8 });
    this.faceTex = sigilTexture(look.seed);
    this.faceMat = new MeshBasicMaterial({ map: this.faceTex, transparent: true, depthWrite: false });
    this.skin = [this.bodyMat, this.legMat, this.faceMat];

    const body = new Mesh(geometry.tile, this.bodyMat);
    body.position.y = LEG + BODY / 2;
    body.castShadow = true;
    this.tilt.add(body);
    for (const z of [1, -1]) {
      const face = new Mesh(geometry.face, this.faceMat);
      face.position.set(0, LEG + BODY / 2, z * (DEPTH / 2 + 0.004));
      if (z < 0) face.rotation.y = Math.PI;
      this.tilt.add(face);
    }
    for (const x of [-0.19, 0.19]) {
      const hip = new Group();
      hip.position.set(x, LEG, 0);
      const leg = new Mesh(geometry.leg, this.legMat);
      leg.castShadow = true;
      hip.add(leg);
      this.legs.push(hip);
      this.tilt.add(hip);
    }
    this.hold.position.y = TOP + 0.16;
    this.tilt.add(this.hold);
    this.root.add(this.tilt);

    this.label = new Tag(anchorAt(this.root, 0, -0.05), "room-name voice-agent", (el) => (el.textContent = look.name), [0.5, 0]);
    // Its name can be clicked and pointed at as well as its body.
    this.label.onClick = () => this.poke();
    this.label.onHover = (on) => this.hover(on);
    this.zzz = new Tag(anchorAt(this.root, 0.25, TOP + 0.2), "room-zzz", (el) => {
      for (let i = 0; i < 3; i++) el.append(Object.assign(document.createElement("span"), { textContent: "z" }));
    });
    this.zzz.visible = false;
    this.bubbleAt = anchorAt(this.root, 0, TOP + 0.62);
    tags.add(this.label);
    tags.add(this.zzz);
  }

  get position(): Vector3 {
    return this.root.position;
  }

  /** Where it is heading, or where it stands: what other figures should keep clear of. */
  get spot(): Vector3 {
    return this.walking ?? this.root.position;
  }

  get busy(): boolean {
    return this.queue.length > 0 || this.walking !== null || this.act !== null || this.leaving !== null;
  }

  /** Listening and idling, maybe strolling, nothing on: free to stop and greet another. */
  get free(): boolean {
    return this.presence === "listening" && !this.working && !this.act && !this.leaving && !this.queue.length && this.hopLeft <= 0;
  }

  /**
   * It holds a task it is working on (`progress` from 0 to 1) at `spot`, or nothing (null). A figure
   * with no spot left, when every station is full, works where it stands.
   */
  setWork(progress: number | null, spot: WorkSpot | null = null) {
    this.working = progress !== null;
    this.spotAt = this.working ? spot : null;
    this.label.value = progress === null ? "" : progress.toFixed(3);
    this.label.className = this.labelClass();
  }

  setBlocked(blocked: boolean) {
    if (blocked && !this.cloud) {
      this.cloud = this.prop(cloud());
      this.cloud.position.y = TOP + 1.05;
    } else if (!blocked && this.cloud) {
      this.drop(this.cloud);
      this.cloud = null;
    }
  }

  /** The pointer came over it (or its name), or left. */
  hover(on: boolean) {
    this.hovered = on;
  }

  private labelClass(): string {
    const p = this.presence;
    const quiet = this.now - this.activeAt > NAME_LINGER;
    return `room-name voice-agent${p === "asleep" ? " asleep" : p === "listening" ? " listening" : ""}${this.working ? " working" : ""}${quiet ? " quiet" : ""}`;
  }

  setPresence(presence: Presence) {
    if (presence === this.presence) return;
    this.presence = presence;
    this.label.className = this.labelClass();
    if (presence === "asleep") this.do({ kind: "walk", to: this.home });
    this.nextWander = this.now + 1500 + Math.random() * 3000;
  }

  /** Queues actions; a sleeping figure wakes for them and goes back to sleep after. */
  do(...actions: Action[]) {
    if (!this.leaving) this.queue.push(...actions);
  }

  /** Drops what is queued. */
  clear() {
    this.queue = [];
    this.walking = null;
  }

  // Acts ------------------------------------------------------------------------------------------

  private play(act: Act) {
    this.act = act;
    this.actT = 0;
  }

  /** Comes into the room by one of its entrances, landing at its home. */
  enter() {
    this.label.visible = false;
    this.heading = this.root.rotation.y = FACING_CAMERA;
    this.play(pick([acts.teleport, acts.parachute, acts.materialize])(this));
  }

  /** Leaves the room by one of its exits; `gone` is called once nothing of it is left to see. */
  exit(runTo: Vector3, offFloor: (p: Vector3) => boolean, gone: () => void) {
    this.clear();
    this.sleep = 0;
    this.hopLeft = 0;
    this.label.visible = false;
    this.zzz.visible = false;
    if (this.bubble) this.tags.delete(this.bubble.tag);
    this.bubble = null;
    this.leaving = gone;
    this.setBlocked(false);
    this.working = false;
    this.spotAt = null;
    this.desk = 0;
    this.restPose(0, 0);
    const exits = [() => acts.runOff(this, runTo, offFloor), () => acts.rocket(this), () => acts.dig(this)];
    this.play(pick(exits)());
  }

  /**
   * Clicked by whoever watches the room. Asleep, it either jumps up startled and grumbles back to
   * sleep or snores on; standing by, it waves; listening, it hops and says hello; at its laptop it
   * is busy. Poked three times in a row, it has had enough.
   */
  poke() {
    if (this.leaving) return;
    // Every click counts, also those while it is still reacting to the last one.
    const now = this.now;
    this.pokes = this.pokes.filter((t) => now - t < 6000);
    this.pokes.push(now);
    if (this.pokes.length >= 3) {
      // After whatever it is doing: an errand of the topic's is never cut short by a click.
      this.pokes = [];
      this.do({ kind: "face", at: VIEWER }, { kind: "say", icon: "no", tone: "bad", ms: 1800 }, { kind: "act", make: acts.shake });
      return;
    }
    if (this.act) return;
    if (this.sleep > 0.5) {
      if (Math.random() < 0.5) {
        // Up at once, startled; it grumbles and lies down again, maybe some other way.
        this.sleep = 0;
        this.dozed = false;
        this.restPose(0, 0);
        this.heading = this.root.rotation.y = FACING_CAMERA;
        this.say("answer", undefined, "warn", 1100);
        this.play(acts.startle(this));
        this.do({ kind: "wait", ms: 300 }, { kind: "say", icon: "note", ms: 1500 }, { kind: "wait", ms: 900 });
      } else {
        this.say("", "zzz", undefined, 1600);
        this.play(acts.snore(this));
      }
      return;
    }
    if (this.desk > 0.5) {
      // Busy: it does not get up.
      this.say("note", undefined, "info", 1500);
      return;
    }
    // On an errand it carries on; a stroll it breaks off to say hello.
    if (this.queue.length || this.hopLeft > 0) return;
    this.walking = null;
    if (this.presence === "listening") this.do({ kind: "face", at: VIEWER }, { kind: "hop" }, { kind: "say", icon: "hello", tone: "info", ms: 1600 });
    else this.do({ kind: "face", at: VIEWER }, { kind: "say", icon: "hello", tone: "info", ms: 2200 }, { kind: "act", make: acts.wave });
  }

  private wake() {
    const ways = [
      () => {
        this.say("note", undefined, undefined, 1400);
        this.play(acts.stretch(this));
      },
      () => this.play(acts.shake(this)),
      () => this.do({ kind: "say", icon: "answer", tone: "warn", ms: 1300 }, { kind: "hop" }),
    ];
    pick(ways)();
  }

  prop<T extends Object3D>(obj: T, parent: Object3D = this.root): T {
    parent.add(obj);
    this.props.add(obj);
    return obj;
  }

  drop(obj: Object3D) {
    if (!this.props.delete(obj)) return;
    obj.removeFromParent();
    // A prop's shapes are shared; its materials are its own.
    obj.traverse((o) => {
      const m = (o as Mesh).material;
      if (m) for (const mat of Array.isArray(m) ? m : [m]) mat.dispose();
    });
  }

  bit(o: BitOptions) {
    this.particles.spawn(o);
  }

  room(): Object3D {
    return this.root.parent ?? this.root;
  }

  later(ms: number, fn: () => void) {
    this.do({ kind: "wait", ms }, { kind: "call", fn });
  }

  // Frames ----------------------------------------------------------------------------------------

  update(dt: number, now: number) {
    this.now = now;
    this.expireBubble(now);
    this.weather(now);
    // Its name shows while it moves or does something, or is pointed at; standing idle, it fades.
    if (this.walking || this.queue.length || this.act || this.hopLeft > 0 || this.bubble || this.hovered) this.activeAt = now;
    this.label.className = this.labelClass();

    if (this.act) {
      this.actT += dt;
      const k = Math.min(1, this.actT / this.act.dur);
      this.act.run(k, dt, this.actT);
      if (k >= 1) {
        const ended = this.act;
        this.act = null;
        ended.done?.();
        if (!this.leaving) this.label.visible = true;
      }
      return;
    }
    if (this.leaving) {
      const gone = this.leaving;
      this.leaving = () => {};
      gone();
      return;
    }

    const occupied = this.busy || this.hopLeft > 0;
    const sleepTarget = this.presence === "asleep" && !occupied ? 1 : 0;
    // Awake with a task and nothing else to do, it goes to its spot and works there.
    const awake = this.working && this.presence !== "asleep" && this.sleep === 0;
    const there = !this.spotAt || this.root.position.distanceTo(this.spotAt.at) < 0.08;
    if (awake && !occupied && !there) this.do({ kind: "walk", to: this.spotAt!.at });
    const deskTarget = awake && !occupied && there ? 1 : 0;
    this.desk += Math.sign(deskTarget - this.desk) * Math.min(Math.abs(deskTarget - this.desk), dt * 2.2);
    this.typing(now);
    if (sleepTarget === 1 && this.sleep === 0) {
      this.pose = pick(POSES);
      this.side = Math.random() < 0.5 ? -1 : 1;
    }
    this.sleep += Math.sign(sleepTarget - this.sleep) * Math.min(Math.abs(sleepTarget - this.sleep), dt * 1.4);
    if (this.sleep >= 0.98) this.dozed = true;
    if (this.dozed && this.sleep <= 0.02) {
      this.dozed = false;
      this.sleep = 0;
      if (this.presence !== "asleep") {
        this.wake();
        if (this.act) return;
      }
    }
    this.zzz.visible = this.sleep > 0.9;
    const s = this.sleep * this.sleep * (3 - 2 * this.sleep);
    this.bodyMat.color.copy(this.color).lerp(GREY, 0.5 * s);

    if (!this.walking && this.hopLeft <= 0 && now >= this.waitUntil) this.next(now);
    if (this.act) return;
    // Standing a while with nothing to do, it turns to face the room's visitor: side on, a figure is
    // only its edge.
    // At its station it faces the station instead.
    if (this.walking || this.queue.length) this.movedAt = now;
    else if (this.desk > 0 && this.spotAt) this.heading = Math.atan2(this.spotAt.face.x - this.root.position.x, this.spotAt.face.z - this.root.position.z);
    else if (now - this.movedAt > 1400) this.heading = FACING_CAMERA;

    let lift = 0;
    let swing = 0;
    if (this.walking) {
      const to = this.walking;
      const pos = this.root.position;
      const dx = to.x - pos.x;
      const dz = to.z - pos.z;
      const dist = Math.hypot(dx, dz);
      const speed = SPEED * (this.queue.length >= HURRY_AT ? 2 : 1) * (this.cloud ? 0.5 : 1);
      if (dist < 0.02) {
        pos.set(to.x, 0, to.z);
        this.walking = null;
      } else {
        const step = Math.min(dist, speed * dt);
        pos.x += (dx / dist) * step;
        pos.z += (dz / dist) * step;
        this.heading = Math.atan2(dx, dz);
        this.stride += step * 7.5;
        swing = Math.sin(this.stride) * 0.6;
        lift = Math.abs(Math.sin(this.stride)) * 0.05;
      }
    }
    if (this.hopLeft > 0) {
      this.hopT += dt / 0.42;
      lift = Math.sin(Math.min(this.hopT, 1) * Math.PI) * 0.45;
      swing = -0.5;
      if (this.hopT >= 1) {
        this.hopT = 0;
        this.hopLeft -= 1;
      }
    }
    this.restPose(s, swing);
    this.root.position.y = lift;
    // Turns toward where it goes, the short way round.
    let turn = this.heading - this.root.rotation.y;
    turn = Math.atan2(Math.sin(turn), Math.cos(turn));
    this.root.rotation.y += turn * Math.min(1, dt * 9);
    // Breathes while it stands.
    this.tilt.scale.set(1, 1 + (this.walking ? 0 : Math.sin(now / 520) * 0.012 * (1 - s)), 1);

    if (!occupied && !this.working && this.presence === "listening" && now > this.nextWander) {
      const spot = this.wanderSpot(this);
      if (spot) this.do({ kind: "walk", to: spot });
      this.nextWander = now + 3500 + Math.random() * 6000;
    }
  }

  /** What it works at: its station's kind, or papers of its own when every station is full. */
  private get workKind(): WorkKind {
    return this.spotAt?.kind ?? "papers";
  }

  /** At the laptop, sparks fly from the keys as it types. */
  private typing(now: number) {
    if (this.desk < 1 || this.workKind !== "laptop" || !this.spotAt) return;
    if (now - this.typed > 380 + Math.random() * 500) {
      this.typed = now;
      const at = this.root.position.clone().lerp(this.spotAt.face, 0.55).setY(0.62);
      this.bit({
        geometry: geometry.spark,
        color: this.color.clone().lerp(new Color(0xffffff), 0.3),
        at,
        velocity: new Vector3((Math.random() - 0.5) * 0.5, 0.9 + Math.random() * 0.5, (Math.random() - 0.5) * 0.5),
        life: 0.7,
        opacity: 0.9,
        spin: 1.5,
      });
    }
  }

  /** The cloud of a blocked figure bobs, and now and then it flashes. */
  private weather(now: number) {
    if (!this.cloud) return;
    this.cloud.position.y = TOP + 1.05 + Math.sin(now / 600) * 0.04;
    const bolt = this.cloud.getObjectByName("bolt");
    if (!bolt) return;
    if (now > this.flashAt + 2400 + Math.random() * 1800) this.flashAt = now;
    bolt.visible = now - this.flashAt < 140 || (now - this.flashAt > 220 && now - this.flashAt < 300);
  }

  /** Stands, or lies in its sleeping pose as far as `s` (0 to 1) has taken it; legs swing as it walks. */
  private restPose(s: number, swing: number) {
    this.root.rotation.x = 0;
    this.root.rotation.z = 0;
    this.tilt.rotation.set(0, 0, 0);
    this.tilt.position.set(0, 0, 0);
    let bend = 0;
    switch (this.pose) {
      case "back":
        // Tipped over its heels, lifted so the body clears the floor.
        this.tilt.rotation.x = -1.3 * s;
        this.tilt.position.y = DEPTH * 0.55 * s;
        bend = -0.9 * s;
        break;
      case "side":
        // Rolled onto one side, legs a little drawn up.
        this.tilt.rotation.z = 1.4 * s * this.side;
        this.tilt.position.set(0.62 * s * this.side, 0.26 * s, 0);
        bend = -0.6 * s;
        break;
      case "sit":
        // Sat on the floor, legs out in front, nodding off.
        this.tilt.position.y = -(LEG - 0.07) * s;
        this.tilt.rotation.x = (0.2 + 0.08 * Math.sin(this.now / 650)) * s;
        bend = -1.45 * s;
        break;
    }
    // At work: sat at the laptop bobbing as it types, stood at the cabinet rummaging, or sat with
    // the papers reading, its head going from one sheet to the next.
    const d = this.desk * this.desk * (3 - 2 * this.desk);
    if (d > 0) {
      const t = this.now;
      switch (this.workKind) {
        case "laptop":
          this.tilt.position.y -= (LEG - 0.07) * d;
          this.tilt.rotation.x += (0.16 + 0.025 * Math.sin(t / 70)) * d;
          bend -= 1.45 * d;
          break;
        case "cabinet":
          this.tilt.rotation.x += (0.24 + 0.14 * Math.max(0, Math.sin(t / 240))) * d;
          this.tilt.rotation.y += Math.sin(t / 900) * 0.15 * d;
          break;
        case "papers":
          this.tilt.position.y -= (LEG - 0.07) * d;
          this.tilt.rotation.x += (0.3 + 0.04 * Math.sin(t / 800)) * d;
          this.tilt.rotation.y += Math.sin(t / 1100) * 0.28 * d;
          bend -= 1.45 * d;
          break;
      }
    }
    this.legs[0].rotation.set(swing + bend, 0, 0);
    this.legs[1].rotation.set(-swing + bend, 0, 0);
  }

  private expireBubble(now: number) {
    if (this.bubble && now > this.bubble.until) {
      this.tags.delete(this.bubble.tag);
      this.bubble = null;
    }
  }

  private next(now: number) {
    const action = this.queue.shift();
    if (!action) return;
    switch (action.kind) {
      case "walk": {
        // Back from an errand while it works, it goes back to its station, not home.
        const to = action.to === this.home && this.working && this.spotAt ? this.spotAt.at : action.to;
        // Behind on its queue, it skips the walk and goes straight there.
        if (this.queue.length >= HURRY_AT * 2) this.root.position.set(to.x, 0, to.z);
        else this.walking = to.clone();
        break;
      }
      case "face":
        this.heading = Math.atan2(action.at.x - this.root.position.x, action.at.z - this.root.position.z);
        break;
      case "say":
        this.say(action.icon, action.text, action.tone, action.ms ?? 2600);
        this.waitUntil = now + 450;
        break;
      case "hop":
        this.hopLeft = action.times ?? 1;
        this.hopT = 0;
        break;
      case "wait":
        this.waitUntil = now + action.ms;
        break;
      case "call":
        action.fn();
        break;
      case "act":
        this.play(action.make(this));
        break;
    }
  }

  private say(icon: string, text: string | undefined, tone: Tone | undefined, ms: number) {
    if (this.bubble) this.tags.delete(this.bubble.tag);
    const words = text && (text.length > 22 ? `${text.slice(0, 21)}…` : text);
    const tag = new Tag(
      this.bubbleAt,
      `room-bubble${tone ? ` ${tone}` : ""}`,
      (el) => {
        if (ICONS[icon]) el.insertAdjacentHTML("beforeend", ICONS[icon]);
        if (words) el.append(Object.assign(document.createElement("span"), { textContent: words }));
      },
      [0.5, 1],
      true,
    );
    this.tags.add(tag);
    this.bubble = { tag, until: this.now + ms };
  }

  dispose() {
    for (const p of [...this.props]) this.drop(p);
    this.bodyMat.dispose();
    this.legMat.dispose();
    this.faceMat.dispose();
    this.faceTex.dispose();
    this.tags.delete(this.label);
    this.tags.delete(this.zzz);
    if (this.bubble) this.tags.delete(this.bubble.tag);
  }
}

const GREY = new Color("#8b939c");

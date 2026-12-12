import {
  BoxGeometry,
  BufferGeometry,
  CircleGeometry,
  Color,
  ConeGeometry,
  CylinderGeometry,
  DoubleSide,
  Float32BufferAttribute,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Plane,
  RingGeometry,
  SphereGeometry,
  Vector3,
  TorusGeometry,
  type Material,
  type Object3D,
} from "three";
import type { BitOptions } from "./particles";

// A figure's set pieces: how it comes into the room, how it leaves, how it wakes up. Each is an act,
// a short animation that takes the figure over while it runs (the figure's usual idling waits) and
// brings its own props, put away when it ends. They play on the stage, which every view of the room
// shares, so all views show the same one.

/** Sizes the acts need from the figure (figure.ts). */
export const LEG = 0.3;
export const BODY = 0.8;
export const DEPTH = 0.46;
export const TOP = LEG + BODY;

export interface Act {
  /** How long it runs, in seconds. */
  dur: number;
  /** One frame: k goes from 0 to 1 over the act, `s` is the seconds since it began. */
  run(k: number, dt: number, s: number): void;
  done?(): void;
}

/** What an act can do to a figure. */
export interface Rig {
  readonly root: Group;
  readonly tilt: Group;
  readonly legs: Group[];
  /** Where a task card it carries sits, over its head. */
  readonly hold: Group;
  /** The materials of its body, legs and face: what clipping applies to. */
  readonly skin: Material[];
  readonly color: Color;
  /** Adds a prop, by default to the figure; it is put away when the act or the figure ends. */
  prop<T extends Object3D>(obj: T, parent?: Object3D): T;
  drop(obj: Object3D): void;
  /** A short-lived speck: dust, smoke, dirt, a glint. */
  bit(options: BitOptions): void;
  /** The room the figure stands in: for what stays put while the figure moves. */
  room(): Object3D;
  /** Queues something for after the act. */
  later(ms: number, fn: () => void): void;
}

const clamp = (x: number) => Math.min(1, Math.max(0, x));
const easeOut = (x: number) => 1 - (1 - x) * (1 - x);
const easeIn = (x: number) => x * x;
const random = (a: number, b: number) => a + Math.random() * (b - a);
const WHITE = new Color(0xffffff);

// Shared shapes; the materials are each prop's own, so they can fade on their own.
const BEAM = new CylinderGeometry(0.55, 0.55, 3.4, 32, 1, true);
const RING = new RingGeometry(0.42, 0.62, 40).rotateX(-Math.PI / 2);
const DOME = new SphereGeometry(0.9, 24, 8, 0, Math.PI * 2, 0, Math.PI / 2);
const PUFF = new SphereGeometry(0.12, 10, 8);
const SPECK = new BoxGeometry(0.07, 0.07, 0.07);
const HOLE = new CircleGeometry(0.58, 36).rotateX(-Math.PI / 2);
const FLAME = new ConeGeometry(0.075, 0.38, 12).rotateX(Math.PI);
const TUBE = new CylinderGeometry(0.085, 0.085, 0.5, 16);
const NOSE = new ConeGeometry(0.085, 0.16, 16);
const LENS = new BoxGeometry(0.27, 0.13, 0.03);
const BRIDGE = new BoxGeometry(0.1, 0.03, 0.03);
const HANDLE = new CylinderGeometry(0.022, 0.022, 0.75, 8);
const BLADE = new BoxGeometry(0.17, 0.2, 0.025);
// The parachute's four cords, from the canopy's rim down to the corners of the figure's head.
const CORDS = (() => {
  const g = new BufferGeometry();
  const p: number[] = [];
  for (const [x, z] of [[-1, 1], [1, 1], [-1, -1], [1, -1]]) p.push(x * 0.62, 0.02, z * 0.62, x * 0.32, -0.92, z * 0.16);
  g.setAttribute("position", new Float32BufferAttribute(p, 3));
  return g;
})();

function glow(color: Color | number, opacity = 0): MeshBasicMaterial {
  return new MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, side: DoubleSide });
}

function setOpacity(obj: Mesh, value: number) {
  (obj.material as MeshBasicMaterial).opacity = value;
}

// Coming in ---------------------------------------------------------------------------------------

/** A beam of light comes down and the figure flickers into it, stretched thin, then settles. */
export function teleport(r: Rig): Act {
  const tint = new Color(0x3d8bff);
  const beam = r.prop(new Mesh(BEAM, glow(tint)));
  beam.position.y = 1.7;
  const ring = r.prop(new Mesh(RING, glow(tint)));
  ring.position.y = 0.04;
  r.tilt.visible = false;
  return {
    dur: 1.6,
    run(k) {
      const open = clamp(k / 0.2);
      const close = clamp((k - 0.7) / 0.3);
      setOpacity(beam, 0.42 * open * (1 - close));
      beam.scale.set(1 - 0.7 * close, open, 1 - 0.7 * close);
      ring.scale.setScalar(0.5 + k * 1.3);
      setOpacity(ring, 0.8 * (1 - k));
      const a = clamp((k - 0.18) / 0.45);
      r.tilt.visible = a >= 1 || (a > 0 && Math.sin(k * 140) > -0.5);
      r.tilt.scale.set(Math.max(0.01, a), 1 + (1 - a) * 1.6, Math.max(0.01, a));
      if (a > 0 && a < 1 && Math.random() < 0.6) {
        r.bit({
          geometry: SPECK,
          color: tint,
          at: r.root.position.clone().add(new Vector3(random(-0.5, 0.5), random(0.1, 1.4), random(-0.5, 0.5))),
          velocity: new Vector3(0, random(0.6, 1.4), 0),
          life: 0.6,
          opacity: 0.8,
        });
      }
    },
    done() {
      r.drop(beam);
      r.drop(ring);
      r.tilt.visible = true;
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/** It floats down under a canopy in its own color, swaying, lands, and the canopy folds away. */
export function parachute(r: Rig): Act {
  const canopy = new Group();
  const dome = new Mesh(DOME, new MeshStandardMaterial({ color: r.color.clone().lerp(WHITE, 0.5), roughness: 0.7, side: DoubleSide }));
  dome.scale.y = 0.55;
  dome.castShadow = true;
  canopy.add(dome, new LineSegments(CORDS, new LineBasicMaterial({ color: 0x6b7480 })));
  canopy.position.y = TOP + 0.92;
  r.prop(canopy);
  const height = 7.5;
  const land = 0.78;
  r.root.position.y = height;
  return {
    dur: 3.4,
    run(k, _dt, s) {
      const fall = clamp(k / land);
      r.root.position.y = height * (1 - fall);
      const swing = 1 - fall;
      r.root.rotation.z = Math.sin(s * 2.4) * 0.16 * swing;
      r.legs[0].rotation.x = Math.sin(s * 4.5) * 0.35 * swing;
      r.legs[1].rotation.x = -Math.sin(s * 4.5) * 0.35 * swing;
      if (k > land) {
        const c = clamp((k - land) / (1 - land));
        // The canopy settles behind it and goes flat; the figure gives a little on landing.
        canopy.scale.set(1 + 0.25 * c, Math.max(0.05, 1 - c), 1 + 0.25 * c);
        canopy.position.set(-0.5 * c, TOP + 0.92 - (TOP + 0.85) * easeOut(c), -0.7 * c);
        canopy.rotation.x = -1.2 * c;
        r.tilt.scale.y = 1 - 0.16 * Math.sin(clamp(c * 2.5) * Math.PI);
      }
    },
    done() {
      r.drop(canopy);
      r.root.position.y = 0;
      r.root.rotation.z = 0;
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/**
 * It is built up from the floor, a band of light rising through it, and comes out wearing dark
 * glasses, which it keeps on a moment.
 */
export function materialize(r: Rig): Act {
  const cut = new Plane(new Vector3(0, -1, 0), 0);
  const glasses = glassesFor(r);
  const skin = [...r.skin, ...glassesMaterials(glasses)];
  for (const m of skin) {
    m.clippingPlanes = [cut];
    m.needsUpdate = true;
  }
  const band = r.prop(new Mesh(RING, glow(r.color.clone().lerp(WHITE, 0.25), 0.85)));
  const build = 0.72;
  return {
    dur: 2.3,
    run(k, _dt, s) {
      const a = clamp(k / build);
      const h = -0.05 + (TOP + 0.2) * a;
      cut.constant = h + r.root.position.y;
      band.position.y = h;
      band.scale.setScalar(0.95 + 0.12 * Math.sin(s * 18));
      setOpacity(band, 0.85 * (1 - clamp((k - build) / (1 - build))));
      if (a < 1 && Math.random() < 0.7) {
        const side = Math.random() < 0.5 ? -1 : 1;
        r.bit({
          geometry: SPECK,
          color: r.color,
          at: r.root.position.clone().add(new Vector3(side * random(0.3, 0.55), h, random(-0.3, 0.3))),
          velocity: new Vector3(side * random(0.2, 0.6), random(0.4, 1), 0),
          life: 0.5,
          opacity: 0.9,
        });
      }
    },
    done() {
      for (const m of skin) {
        m.clippingPlanes = null;
        m.needsUpdate = true;
      }
      r.drop(band);
      r.later(2600, () => r.drop(glasses));
    },
  };
}

function glassesFor(r: Rig): Group {
  const g = new Group();
  const mat = new MeshStandardMaterial({ color: 0x0c0f13, roughness: 0.18, metalness: 0.4 });
  for (const x of [-0.17, 0.17]) {
    const lens = new Mesh(LENS, mat);
    lens.position.x = x;
    g.add(lens);
  }
  g.add(new Mesh(BRIDGE, mat));
  g.position.set(0, LEG + BODY * 0.63, DEPTH / 2 + 0.03);
  return r.prop(g, r.tilt);
}

function glassesMaterials(g: Group): Material[] {
  return [(g.children[0] as Mesh).material as Material];
}

// Leaving -----------------------------------------------------------------------------------------

/** It runs for the nearest edge, kicking up dust, and goes over it. */
export function runOff(r: Rig, to: Vector3, offFloor: (p: Vector3) => boolean): Act {
  const speed = 2.8;
  // It looks round at the edge it makes for, crouches, and is off.
  const ready = 0.55;
  const from = r.root.position.clone();
  const distance = from.distanceTo(to);
  const heading = Math.atan2(to.x - from.x, to.z - from.z);
  let fall = 0;
  let dust = 0;
  return {
    dur: ready + distance / speed + 1.1,
    run(_k, dt, s) {
      const pos = r.root.position;
      if (s < ready) {
        const turn = Math.atan2(Math.sin(heading - r.root.rotation.y), Math.cos(heading - r.root.rotation.y));
        r.root.rotation.y += turn * Math.min(1, dt * 10);
        r.tilt.scale.y = 1 - 0.12 * Math.sin((s / ready) * Math.PI);
        return;
      }
      r.tilt.scale.y = 1;
      const dir = new Vector3().subVectors(to, pos).setY(0);
      if (dir.length() > 0.05) {
        pos.addScaledVector(dir.normalize(), speed * dt);
        r.root.rotation.y = Math.atan2(dir.x, dir.z);
      }
      const stride = Math.sin(s * 22);
      r.legs[0].rotation.x = stride * 0.9;
      r.legs[1].rotation.x = -stride * 0.9;
      r.tilt.rotation.x = 0.22;
      if (offFloor(pos)) {
        fall += 9.8 * dt;
        pos.y -= fall * dt;
        r.tilt.rotation.x += fall * dt * 1.5;
      } else {
        pos.y = Math.abs(stride) * 0.06;
        dust += dt;
        if (dust > 0.05) {
          dust = 0;
          r.bit({
            geometry: PUFF,
            color: 0xaab2bb,
            at: pos.clone().setY(0.08),
            velocity: new Vector3(random(-0.2, 0.2), random(0.2, 0.5), random(-0.2, 0.2)),
            life: 0.7,
            grow: 1.6,
            opacity: 0.55,
          });
        }
      }
    },
  };
}

/** Two little rockets on its back light up; it shakes, lifts off and is gone in a trail of smoke. */
export function rocket(r: Rig): Act {
  const pack = new Group();
  const metal = new MeshStandardMaterial({ color: 0xb9c1ca, roughness: 0.35, metalness: 0.5 });
  const red = new MeshStandardMaterial({ color: 0xd8473a, roughness: 0.5 });
  const fire = glow(0xffa630, 1);
  const flames: Mesh[] = [];
  for (const x of [-0.17, 0.17]) {
    const tube = new Mesh(TUBE, metal);
    tube.position.set(x, 0, 0);
    tube.castShadow = true;
    const nose = new Mesh(NOSE, red);
    nose.position.set(x, 0.33, 0);
    const flame = new Mesh(FLAME, fire);
    flame.position.set(x, -0.44, 0);
    flame.scale.setScalar(0.01);
    flames.push(flame);
    pack.add(tube, nose, flame);
  }
  pack.position.set(0, LEG + BODY * 0.48, -DEPTH / 2 - 0.1);
  r.prop(pack, r.tilt);
  const x0 = r.root.position.x;
  const ignite = 0.3;
  return {
    dur: 3,
    run(k, _dt, s) {
      const lit = clamp(k / ignite);
      for (const f of flames) f.scale.set(1, (0.4 + Math.random() * 0.5) * lit * (k > ignite ? 1.6 : 1), 1);
      if (k < ignite) {
        r.root.position.x = x0 + Math.sin(s * 70) * 0.025;
        r.tilt.scale.y = 1 - 0.1 * lit;
        r.legs[0].rotation.x = r.legs[1].rotation.x = 0;
        return;
      }
      const u = (k - ignite) / (1 - ignite);
      r.root.position.x = x0;
      r.root.position.y = 14 * Math.pow(u, 2.2);
      r.root.rotation.z = Math.sin(s * 9) * 0.05;
      r.tilt.scale.y = 1 + 0.06 * clamp(u * 4);
      r.legs[0].rotation.x = r.legs[1].rotation.x = 0.25;
      if (u < 0.75) {
        const at = new Vector3();
        flames[Math.random() < 0.5 ? 0 : 1].getWorldPosition(at);
        r.bit({
          geometry: PUFF,
          color: 0xc5ccd3,
          at,
          velocity: new Vector3(random(-0.3, 0.3), random(-0.6, -0.1), random(-0.3, 0.3)),
          life: 1.1,
          grow: 2.4,
          opacity: 0.75,
        });
      }
    },
  };
}

/** A hole opens at its feet; it digs, dirt flying, and drops in, and the hole closes over it. */
export function dig(r: Rig): Act {
  const hole = new Mesh(HOLE, new MeshBasicMaterial({ color: 0x15181c }));
  hole.position.copy(r.root.position).setY(0.04);
  hole.scale.setScalar(0.01);
  r.prop(hole, r.room());
  const shovel = new Group();
  const wood = new MeshStandardMaterial({ color: 0x8a6a4a, roughness: 0.8 });
  const steel = new MeshStandardMaterial({ color: 0x9aa3ad, roughness: 0.4, metalness: 0.5 });
  const handle = new Mesh(HANDLE, wood);
  handle.position.y = 0.2;
  const blade = new Mesh(BLADE, steel);
  blade.position.y = -0.24;
  shovel.add(handle, blade);
  shovel.position.set(0.52, LEG + 0.2, 0.12);
  r.prop(shovel, r.tilt);
  let dirt = 0;
  return {
    dur: 3.2,
    run(k, dt, s) {
      hole.scale.setScalar(Math.max(0.01, easeOut(clamp(k / 0.15)) * (1 - easeIn(clamp((k - 0.86) / 0.14)))));
      const digging = k > 0.08 && k < 0.56;
      shovel.rotation.x = digging ? Math.sin(s * 11) * 0.7 : 0;
      r.root.position.y = digging ? -Math.abs(Math.sin(s * 11)) * 0.05 : r.root.position.y;
      if (digging) {
        dirt += dt;
        if (dirt > 0.035) {
          dirt = 0;
          const out = Math.random() * Math.PI * 2;
          r.bit({
            geometry: SPECK,
            color: 0x7b6a58,
            at: hole.position.clone().add(new Vector3(Math.cos(out) * 0.4, 0.1, Math.sin(out) * 0.4)),
            velocity: new Vector3(Math.cos(out) * random(0.6, 1.4), random(1.8, 3), Math.sin(out) * random(0.6, 1.4)),
            life: 0.9,
            gravity: 9,
          });
        }
      }
      if (k >= 0.56) {
        r.root.position.y = -(TOP + 0.5) * easeIn(clamp((k - 0.56) / 0.3));
        r.tilt.rotation.z = Math.sin(s * 30) * 0.06 * (1 - clamp((k - 0.56) / 0.3));
      }
    },
  };
}

// Waking up ---------------------------------------------------------------------------------------

/** It stretches tall and thin, then back. */
export function stretch(r: Rig): Act {
  return {
    dur: 1.1,
    run(k) {
      const e = Math.sin(k * Math.PI);
      r.tilt.scale.set(1 - 0.12 * e, 1 + 0.26 * e, 1 - 0.12 * e);
      r.legs[0].rotation.x = r.legs[1].rotation.x = 0;
    },
    done() {
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/** Poked in its sleep: it springs up in the air, legs out, and lands with a wobble. */
export function startle(r: Rig): Act {
  return {
    dur: 0.9,
    run(k, _dt, s) {
      const up = Math.sin(clamp(k / 0.6) * Math.PI);
      r.root.position.y = up * 0.65;
      r.tilt.scale.set(1 - 0.1 * up, 1 + 0.18 * up, 1 - 0.1 * up);
      r.legs[0].rotation.set(0, 0, -0.5 * up);
      r.legs[1].rotation.set(0, 0, 0.5 * up);
      r.root.rotation.z = k > 0.6 ? Math.sin(s * 30) * 0.12 * (1 - k) * 2.5 : 0;
    },
    done() {
      r.root.position.y = 0;
      r.root.rotation.z = 0;
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/** Poked in its sleep, it does not wake: a twitch and a snore, and it sleeps on. */
export function snore(r: Rig): Act {
  const base = r.tilt.position.y;
  return {
    dur: 1,
    run(k, _dt, s) {
      r.tilt.position.y = base + Math.abs(Math.sin(k * Math.PI * 2)) * 0.06;
      r.root.rotation.z = Math.sin(s * 25) * 0.05 * (1 - k);
    },
    done() {
      r.tilt.position.y = base;
      r.root.rotation.z = 0;
    },
  };
}

/** It shakes itself awake, like a dog out of the water. */
export function shake(r: Rig): Act {
  return {
    dur: 0.9,
    run(k, _dt, s) {
      r.root.rotation.z = Math.sin(s * 30) * 0.22 * (1 - k);
    },
    done() {
      r.root.rotation.z = 0;
    },
  };
}

// Work --------------------------------------------------------------------------------------------

/** Its work comes back from review: the card jumps off its head and lands again, and it hangs its head. */
export function sulk(r: Rig): Act {
  const base = r.hold.position.y;
  return {
    dur: 2.2,
    run(k) {
      const jump = clamp(k / 0.35);
      r.hold.position.y = base + Math.sin(jump * Math.PI) * 0.9;
      r.hold.rotation.x = jump < 1 ? jump * Math.PI * 2 : 0;
      const droop = Math.sin(clamp((k - 0.3) / 0.7) * Math.PI);
      r.tilt.rotation.x = 0.42 * droop;
      r.tilt.scale.set(1, 1 - 0.08 * droop, 1);
      r.legs[0].rotation.x = r.legs[1].rotation.x = -0.2 * droop;
    },
    done() {
      r.hold.position.y = base;
      r.hold.rotation.x = 0;
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/** It nods off on its feet, the head dropping and jerking up. */
export function nodOff(r: Rig): Act {
  return {
    dur: 2.2,
    run(k, _dt, s) {
      const nod = Math.abs(Math.sin(s * 2.6));
      r.tilt.rotation.x = (0.15 + 0.3 * nod) * (1 - clamp((k - 0.85) / 0.15));
      r.legs[0].rotation.x = r.legs[1].rotation.x = -0.15 * nod;
    },
  };
}

/** It loses its signal: it flickers like a bad picture and goes grey at the edges. */
export function lostSignal(r: Rig): Act {
  return {
    dur: 1.8,
    run(k, _dt, s) {
      const glitch = Math.sin(s * 47) * Math.sin(s * 13);
      r.tilt.visible = k > 0.9 || glitch > -0.55;
      r.tilt.position.x = glitch > 0.6 ? 0.06 : glitch < -0.6 ? -0.06 : 0;
      r.tilt.scale.set(1, glitch > 0.75 ? 0.9 : 1, 1);
    },
    done() {
      r.tilt.visible = true;
      r.tilt.position.x = 0;
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

/** A point on the floor in front of the figure, the way it faces, or turned `aside` from it. */
function inFront(r: Rig, distance: number, aside = 0): Vector3 {
  const a = r.root.rotation.y + aside;
  return r.root.position.clone().add(new Vector3(Math.sin(a) * distance, 0, Math.cos(a) * distance)).setY(0);
}

const BUTTON_BASE = new CylinderGeometry(0.28, 0.33, 0.14, 28);
const BUTTON_CAP = new CylinderGeometry(0.19, 0.19, 0.12, 28);
const WAVE = new RingGeometry(0.85, 1, 48).rotateX(-Math.PI / 2);

/** Something with a real effect: a big red button comes up out of the floor and it presses it. */
export function pressButton(r: Rig): Act {
  const button = new Group();
  const base = new Mesh(BUTTON_BASE, new MeshStandardMaterial({ color: 0x2a3038, roughness: 0.5 }));
  base.position.y = 0.07;
  const cap = new Mesh(BUTTON_CAP, new MeshStandardMaterial({ color: 0xe0413a, roughness: 0.35, emissive: 0x5a0d08 }));
  cap.position.y = 0.19;
  base.castShadow = cap.castShadow = true;
  button.add(base, cap);
  // Off to its right: straight in front, its name would hide it.
  button.position.copy(inFront(r, 0.7, 1)).setY(-0.3);
  r.prop(button, r.room());
  const wave = r.prop(new Mesh(WAVE, glow(0xe0413a)), r.room());
  wave.position.copy(button.position).setY(0.05);
  return {
    dur: 2.4,
    run(k) {
      const up = easeOut(clamp(k / 0.22)) * (1 - easeIn(clamp((k - 0.85) / 0.15)));
      button.position.y = -0.3 + 0.3 * up;
      const lean = Math.sin(clamp((k - 0.22) / 0.4) * Math.PI);
      r.tilt.rotation.x = 0.5 * lean;
      r.tilt.scale.set(1, 1 - 0.08 * lean, 1);
      cap.position.y = 0.19 - 0.08 * clamp((lean - 0.7) / 0.3);
      const w = clamp((k - 0.4) / 0.45);
      wave.scale.setScalar(0.3 + w * 4);
      setOpacity(wave, w > 0 ? 0.7 * (1 - w) : 0);
    },
    done() {
      r.drop(button);
      r.drop(wave);
      r.tilt.scale.set(1, 1, 1);
    },
  };
}

const KEY_RING = new TorusGeometry(0.11, 0.035, 10, 24);
const KEY_SHAFT = new BoxGeometry(0.05, 0.36, 0.05);
const KEY_TOOTH = new BoxGeometry(0.1, 0.05, 0.05);
const GOLD = 0xe8b931;

/** An approval granted: a golden key spins down over its head and turns with a click. */
export function keyTurn(r: Rig): Act {
  const key = new Group();
  const gold = new MeshStandardMaterial({ color: GOLD, roughness: 0.25, metalness: 0.75, emissive: 0x3a2a00 });
  const ring = new Mesh(KEY_RING, gold);
  ring.position.y = 0.25;
  const shaft = new Mesh(KEY_SHAFT, gold);
  const teeth = [new Mesh(KEY_TOOTH, gold), new Mesh(KEY_TOOTH, gold)];
  teeth[0].position.set(0.06, -0.12, 0);
  teeth[1].position.set(0.06, -0.04, 0);
  key.add(ring, shaft, ...teeth);
  r.prop(key);
  const flash = r.prop(new Mesh(RING, glow(GOLD)));
  let clicked = false;
  return {
    dur: 2.2,
    run(k, _dt, s) {
      const come = easeOut(clamp(k / 0.35));
      key.scale.setScalar(Math.max(0.01, come * (1 - easeIn(clamp((k - 0.85) / 0.15)))));
      key.position.y = TOP + 1.6 - 0.55 * come;
      key.rotation.y = k < 0.55 ? s * 9 : FACING_VIEW;
      // The click: a quarter turn, a flash and a little jump.
      const turn = clamp((k - 0.6) / 0.08);
      key.rotation.z = (-Math.PI / 2) * turn;
      if (turn >= 1 && !clicked) {
        clicked = true;
        for (let i = 0; i < 14; i++) {
          const out = (i / 14) * Math.PI * 2;
          r.bit({
            geometry: SPECK,
            color: GOLD,
            at: key.getWorldPosition(new Vector3()),
            velocity: new Vector3(Math.cos(out) * 1.6, Math.sin(out) * 1.6 + 0.4, 0.3),
            life: 0.6,
          });
        }
      }
      const f = clamp((k - 0.66) / 0.25);
      flash.position.y = key.position.y;
      flash.scale.setScalar(0.4 + f * 1.4);
      setOpacity(flash, f > 0 ? 0.8 * (1 - f) : 0);
      r.root.position.y = Math.sin(clamp((k - 0.66) / 0.18) * Math.PI) * 0.22;
    },
    done() {
      r.drop(key);
      r.drop(flash);
      r.root.position.y = 0;
    },
  };
}

const FRAME_SIDE = new BoxGeometry(0.08, 1.35, 0.1);
const FRAME_TOP = new BoxGeometry(0.76, 0.08, 0.1);
const DOOR = new BoxGeometry(0.62, 1.27, 0.05).translate(0.31, 0, 0);

/** An approval denied: a door shoots up in front of it and slams shut; it jumps back. */
export function doorShut(r: Rig): Act {
  const door = new Group();
  const ink = new MeshStandardMaterial({ color: 0x2a3038, roughness: 0.5 });
  const wood = new MeshStandardMaterial({ color: 0x9b7653, roughness: 0.75 });
  for (const x of [-0.35, 0.35]) {
    const side = new Mesh(FRAME_SIDE, ink);
    side.position.set(x, 0.675, 0);
    door.add(side);
  }
  const top = new Mesh(FRAME_TOP, ink);
  top.position.y = 1.31;
  const hinge = new Group();
  hinge.position.set(-0.31, 0.665, 0);
  const panel = new Mesh(DOOR, wood);
  panel.castShadow = true;
  hinge.add(panel);
  door.add(top, hinge);
  door.position.copy(inFront(r, 0.75));
  door.rotation.y = r.root.rotation.y;
  r.prop(door, r.room());
  const home = r.root.position.clone();
  const back = new Vector3(-Math.sin(r.root.rotation.y), 0, -Math.cos(r.root.rotation.y)).multiplyScalar(0.25);
  let slammed = false;
  return {
    dur: 2.4,
    run(k, _dt, s) {
      const up = easeOut(clamp(k / 0.18)) * (1 - easeIn(clamp((k - 0.82) / 0.18)));
      door.scale.set(1, Math.max(0.01, up), 1);
      const swing = easeIn(clamp((k - 0.2) / 0.18));
      hinge.rotation.y = -1.5 * (1 - swing);
      if (swing >= 1 && !slammed) {
        slammed = true;
        for (let i = 0; i < 10; i++) {
          r.bit({
            geometry: PUFF,
            color: 0xaab2bb,
            at: door.position.clone().add(new Vector3(random(-0.4, 0.4), 0.06, random(-0.1, 0.1))),
            velocity: new Vector3(random(-0.6, 0.6), random(0.1, 0.4), random(-0.6, 0.6)),
            life: 0.7,
            grow: 1.4,
            opacity: 0.5,
          });
        }
      }
      // Startled, it hops back from the door and comes forward again once it is gone.
      const jolt = Math.sin(clamp((k - 0.38) / 0.5) * Math.PI);
      r.root.position.set(home.x + back.x * jolt, Math.sin(clamp((k - 0.38) / 0.16) * Math.PI) * 0.18, home.z + back.z * jolt);
      r.root.rotation.z = Math.sin(s * 35) * 0.08 * clamp(1 - Math.abs(k - 0.45) / 0.1);
    },
    done() {
      r.drop(door);
      r.root.position.copy(home);
      r.root.rotation.z = 0;
    },
  };
}

// The camera's side: a figure facing it shows its face (view.ts).
const FACING_VIEW = Math.atan2(9, 12.7);

/** Waving goodbye: it sways and lifts a leg to the side, twice. */
export function wave(r: Rig): Act {
  return {
    dur: 2.6,
    run(k, _dt, s) {
      const on = Math.sin(k * Math.PI);
      r.tilt.rotation.z = Math.sin(s * 7) * 0.14 * on;
      r.legs[1].rotation.z = (0.7 + Math.sin(s * 14) * 0.35) * on;
      r.legs[0].rotation.x = 0;
    },
    done() {
      r.legs[1].rotation.z = 0;
      r.tilt.rotation.z = 0;
    },
  };
}

/** Two figures that run into each other: a lean and a hop toward the other, a high five at the top. */
export function highFive(r: Rig): Act {
  return {
    dur: 1,
    run(k) {
      const hop = Math.sin(clamp((k - 0.2) / 0.5) * Math.PI);
      r.root.position.y = hop * 0.42;
      r.tilt.rotation.x = 0.32 * Math.sin(clamp(k / 0.9) * Math.PI);
      r.legs[0].rotation.x = r.legs[1].rotation.x = -0.45 * hop;
    },
    done() {
      r.root.position.y = 0;
    },
  };
}

/** Thrown at by a paper plane: it jerks, startled. */
export function jolt(r: Rig): Act {
  return {
    dur: 0.5,
    run(k, _dt, s) {
      r.tilt.rotation.x = -0.35 * Math.sin(k * Math.PI);
      r.root.rotation.z = Math.sin(s * 40) * 0.1 * (1 - k);
    },
    done() {
      r.root.rotation.z = 0;
    },
  };
}

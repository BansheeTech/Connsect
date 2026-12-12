import { DoubleSide, Mesh, MeshBasicMaterial, Vector3, type BufferGeometry, type Color, type Object3D } from "three";

// Specks in the room: dust, smoke, dirt, sparks, confetti, fireworks. They belong to the room, not to
// whoever made them, so the smoke of a figure that has flown off settles after it is gone.

export interface BitOptions {
  geometry: BufferGeometry;
  color: Color | number | string;
  at: Vector3;
  velocity: Vector3;
  /** Seconds. */
  life: number;
  /** How much it grows over its life: 2 ends three times its size. */
  grow?: number;
  gravity?: number;
  opacity?: number;
  /** Turns per second, for confetti. */
  spin?: number;
}

interface Bit {
  mesh: Mesh;
  velocity: Vector3;
  age: number;
  life: number;
  grow: number;
  gravity: number;
  opacity: number;
  spin: number;
}

export class Particles {
  private readonly bits: Bit[] = [];

  constructor(private readonly parent: Object3D) {}

  spawn(o: BitOptions) {
    const mat = new MeshBasicMaterial({ color: o.color, transparent: true, opacity: o.opacity ?? 1, depthWrite: false, side: DoubleSide });
    const mesh = new Mesh(o.geometry, mat);
    mesh.position.copy(o.at);
    mesh.rotation.set(Math.random() * 3, Math.random() * 3, 0);
    this.parent.add(mesh);
    this.bits.push({
      mesh,
      velocity: o.velocity.clone(),
      age: 0,
      life: o.life,
      grow: o.grow ?? 0,
      gravity: o.gravity ?? 0,
      opacity: o.opacity ?? 1,
      spin: (o.spin ?? 0) * Math.PI * 2,
    });
  }

  update(dt: number) {
    for (let i = this.bits.length - 1; i >= 0; i--) {
      const b = this.bits[i];
      b.age += dt;
      const k = b.age / b.life;
      if (k >= 1) {
        this.remove(b);
        this.bits.splice(i, 1);
        continue;
      }
      b.velocity.y -= b.gravity * dt;
      b.mesh.position.addScaledVector(b.velocity, dt);
      // Nothing goes through the floor: dirt and confetti land on it, smoke spreads along it.
      if (b.mesh.position.y < 0.03) {
        b.mesh.position.y = 0.03;
        if (b.gravity) {
          b.velocity.set(0, 0, 0);
          b.spin = 0;
        } else b.velocity.y = 0;
      }
      if (b.spin) {
        b.mesh.rotation.x += b.spin * dt;
        b.mesh.rotation.z += b.spin * 0.6 * dt;
      }
      b.mesh.scale.setScalar(1 + b.grow * k);
      (b.mesh.material as MeshBasicMaterial).opacity = b.opacity * (1 - k * k);
    }
  }

  clear() {
    for (const b of this.bits) this.remove(b);
    this.bits.length = 0;
  }

  private remove(b: Bit) {
    b.mesh.removeFromParent();
    (b.mesh.material as MeshBasicMaterial).dispose();
  }
}

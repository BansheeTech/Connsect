import { BoxGeometry, Color, Group, Mesh, MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, Vector3, type Material } from "three";

// Where agents work on their tasks: a low table with a laptop, a filing cabinet, and another table
// with a pile of papers.
// Each has two places to work from; an agent who starts on a task takes a free one, by chance, and
// when none is free it shares the least crowded, two to a station. The station moves with its use:
// the screen lights up in its user's color, the drawer slides in and out, a sheet turns over.

export type WorkKind = "laptop" | "cabinet" | "papers";

/** A place to work from: where to stand or sit, and what to face. */
export interface WorkSpot {
  kind: WorkKind;
  at: Vector3;
  face: Vector3;
}

const UP = new Vector3(0, 1, 0);

// A low table's top: the laptop's is long, to sit two side by side; the papers' square, a reader
// on each side.
const TABLE_Y = 0.39;
// The bottom sheet of the pile, resting on the table's top.
const PILE_Y = TABLE_Y + 0.03 + 0.011;
const g = {
  tableTop: new BoxGeometry(0.75, 0.06, 1.25),
  squareTop: new BoxGeometry(0.9, 0.06, 0.9),
  tableLeg: new BoxGeometry(0.06, 0.36, 0.06),
  laptopBase: new BoxGeometry(0.34, 0.03, 0.48),
  laptopLid: new BoxGeometry(0.025, 0.3, 0.48).translate(0, 0.15, 0),
  screen: new PlaneGeometry(0.42, 0.25).rotateY(-Math.PI / 2).translate(0, 0.15, 0),
  cabinet: new BoxGeometry(0.6, 1.3, 0.7),
  drawer: new BoxGeometry(0.06, 0.34, 0.6),
  handle: new BoxGeometry(0.04, 0.04, 0.2),
  sheet: new BoxGeometry(0.5, 0.022, 0.64),
};

export class Station {
  readonly group = new Group();
  readonly spots: WorkSpot[];
  /** Who works at each spot, or null where it is free. */
  readonly users: (unknown | null)[];
  private readonly mats: Material[] = [];
  private screen: MeshBasicMaterial | null = null;
  private drawer: Group | null = null;
  private pile: Mesh[] = [];
  private flip: { sheet: Mesh; t: number } | null = null;
  private nextFlip = 0;

  /**
   * `turn` rotates the station about its place: unturned, its working side (the drawers, the open
   * laptop) looks west, and that is where its spots are.
   */
  constructor(
    readonly kind: WorkKind,
    readonly at: Vector3,
    turn: number,
    paper: MeshStandardMaterial,
    ink: MeshStandardMaterial,
  ) {
    this.group.position.copy(at);
    this.group.rotation.y = turn;
    // Spots in the station's own frame, turned and placed with it: two on the working side, a little
    // apart, facing it; the papers are worked on from either side.
    const place = (x: number, z: number, faceX = 0) => ({
      kind,
      at: new Vector3(x, 0, z).applyAxisAngle(UP, turn).add(at),
      face: new Vector3(faceX, 0, z).applyAxisAngle(UP, turn).add(at),
    });
    if (kind === "laptop") {
      this.buildTable(ink, g.tableTop, 0.3, 0.55);
      this.buildLaptop();
      this.spots = [place(-0.78, -0.3), place(-0.78, 0.32)];
    } else if (kind === "cabinet") {
      this.buildCabinet(ink);
      this.spots = [place(-0.85, 0), place(-0.85, 0.75, 0)];
    } else {
      this.buildTable(ink, g.squareTop, 0.38, 0.38);
      this.buildPile(paper);
      this.spots = [place(-0.85, 0), place(0.85, 0)];
    }
    this.users = this.spots.map(() => null);
  }

  private own<T extends Material>(m: T): T {
    this.mats.push(m);
    return m;
  }

  /** A low wooden table: its top, and a leg under each corner (`lx`, `lz` from the middle). */
  private buildTable(ink: MeshStandardMaterial, topShape: BoxGeometry, lx: number, lz: number) {
    const wood = this.own(new MeshStandardMaterial({ color: 0xb48a5a, roughness: 0.7 }));
    const top = new Mesh(topShape, wood);
    top.position.y = TABLE_Y;
    top.castShadow = top.receiveShadow = true;
    this.group.add(top);
    for (const [x, z] of [[-lx, -lz], [lx, -lz], [-lx, lz], [lx, lz]]) {
      const leg = new Mesh(g.tableLeg, ink);
      leg.position.set(x, 0.18, z);
      this.group.add(leg);
    }
  }

  private buildLaptop() {
    // The laptop opens toward the west, where its users sit.
    const shell = this.own(new MeshStandardMaterial({ color: 0x9aa3ad, roughness: 0.4, metalness: 0.4 }));
    const laptop = new Group();
    const base = new Mesh(g.laptopBase, shell);
    base.castShadow = true;
    const lid = new Group();
    lid.position.set(0.16, 0.015, 0);
    lid.rotation.z = -0.3;
    const back = new Mesh(g.laptopLid, shell);
    back.castShadow = true;
    this.screen = this.own(new MeshBasicMaterial({ color: 0x2a3038 }));
    const screen = new Mesh(g.screen, this.screen);
    screen.position.x = -0.014;
    lid.add(back, screen);
    laptop.add(base, lid);
    laptop.position.y = 0.435;
    this.group.add(laptop);
  }

  private buildCabinet(ink: MeshStandardMaterial) {
    const steel = this.own(new MeshStandardMaterial({ color: 0x8f9aa6, roughness: 0.45, metalness: 0.35 }));
    const body = new Mesh(g.cabinet, steel);
    body.position.y = 0.65;
    body.castShadow = true;
    this.group.add(body);
    // Three drawer fronts on the west face; the top one slides out.
    for (let i = 0; i < 3; i++) {
      const drawer = new Group();
      const front = new Mesh(g.drawer, steel);
      const handle = new Mesh(g.handle, ink);
      handle.position.x = -0.05;
      drawer.add(front, handle);
      drawer.position.set(-0.31, 1.08 - i * 0.4, 0);
      this.group.add(drawer);
      if (i === 0) this.drawer = drawer;
    }
  }

  /** The pile of papers, on the table. */
  private buildPile(paper: MeshStandardMaterial) {
    for (let i = 0; i < 7; i++) {
      const sheet = new Mesh(g.sheet, paper);
      sheet.position.set(((i * 13) % 5 - 2) * 0.025, PILE_Y + i * 0.024, ((i * 7) % 5 - 2) * 0.025);
      sheet.rotation.y = ((i * 29) % 9 - 4) * 0.07;
      sheet.castShadow = sheet.receiveShadow = true;
      this.group.add(sheet);
      this.pile.push(sheet);
    }
  }

  /** The spot it would give to someone now, or null when both are taken. */
  free(): number | null {
    const i = this.users.indexOf(null);
    return i < 0 ? null : i;
  }

  get taken(): number {
    return this.users.filter(Boolean).length;
  }

  /** One frame: the station shows whether it is in use. `tint` is the color of its first user. */
  update(now: number, dt: number, tint: Color | null) {
    const busy = this.taken > 0;
    if (this.screen) {
      const target = tint ? tint.clone().lerp(new Color(0xffffff), 0.55) : new Color(0x2a3038);
      this.screen.color.lerp(target, Math.min(1, dt * 4));
    }
    if (this.drawer) {
      const out = busy ? 0.18 + 0.12 * Math.sin(now / 520) : 0;
      this.drawer.position.x += (-0.31 - out - this.drawer.position.x) * Math.min(1, dt * 6);
    }
    if (this.pile.length) {
      // Now and then the top sheet lifts, turns over and lands back.
      if (busy && !this.flip && now > this.nextFlip) {
        this.flip = { sheet: this.pile[this.pile.length - 1], t: 0 };
        this.nextFlip = now + 1400 + Math.random() * 1600;
      }
      if (this.flip) {
        const f = this.flip;
        f.t += dt / 0.7;
        const k = Math.min(1, f.t);
        const top = PILE_Y + (this.pile.length - 1) * 0.024;
        f.sheet.position.y = top + Math.sin(k * Math.PI) * 0.45;
        f.sheet.rotation.z = k * Math.PI;
        if (k >= 1) {
          f.sheet.rotation.z = 0;
          f.sheet.position.y = top;
          this.flip = null;
        }
      }
    }
  }

  dispose() {
    for (const m of this.mats) m.dispose();
  }
}

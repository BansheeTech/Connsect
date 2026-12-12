import {
  ACESFilmicToneMapping,
  OrthographicCamera,
  PCFShadowMap,
  Raycaster,
  SRGBColorSpace,
  Vector2,
  Vector3,
  WebGLRenderer,
  type Object3D,
  type Scene,
} from "three";
import type { Tag } from "./tags";

// One look at a room: a canvas and a layer of words over it, framed to the element it sits in. The
// room itself (stage.ts) is shared, so every view of a topic's room shows the same figures in the
// same places; each view only draws it, from the same angle, at its own size.

// The room's box, board and labels included, that every view frames.
// Wide enough for the name plates that lie outside the floor, past its left and right edges.
const HALF_W = 6.2;
const HALF_D = 3.8;
const LOW = -0.6;
const HIGH = 2.3;

const point = new Vector3();

/** Something under the pointer that answers a click: a figure, as the stage finds it. */
export interface Pickable {
  poke(): void;
  hover(on: boolean): void;
}

export class StageView {
  /** Set by the stage this view shows: what is under a ray from the camera. */
  pick: ((ray: Raycaster) => Pickable | undefined) | null = null;
  private readonly ray = new Raycaster();
  private readonly pointer = new Vector2();
  readonly camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 100);
  private readonly renderer: WebGLRenderer;
  private readonly layer = document.createElement("div");
  private readonly elements = new Map<Tag, HTMLElement>();
  private readonly resize: ResizeObserver;
  private width = 1;
  private height = 1;

  constructor(private readonly host: HTMLElement) {
    this.renderer = new WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.05;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = PCFShadowMap;
    // A figure that materializes is cut off above a rising plane (acts.ts).
    this.renderer.localClippingEnabled = true;
    this.layer.className = "room-labels";
    host.append(this.renderer.domElement, this.layer);

    // Seen from the front right, a little above: an isometric board with depth.
    this.camera.position.set(9, 11, 13);
    this.camera.lookAt(0, 0, 0.3);

    this.resize = new ResizeObserver(() => this.fit());
    this.resize.observe(host);
    this.fit();

    // A figure can be clicked: the pointer turns to a hand over one.
    const canvas = this.renderer.domElement;
    canvas.addEventListener("pointermove", this.hover);
    canvas.addEventListener("pointerleave", this.leave);
    canvas.addEventListener("click", this.click);
    // The browser can take a 3D context back (it keeps only so many); the view says so, and says so
    // again if it is given back.
    canvas.addEventListener("webglcontextlost", this.lost);
    canvas.addEventListener("webglcontextrestored", this.restored);
  }

  /** Told when the view loses its picture (true) and when it gets it back (false). */
  onSignal: ((lost: boolean) => void) | null = null;

  private readonly lost = (e: Event) => {
    e.preventDefault();
    this.onSignal?.(true);
  };

  private readonly restored = () => {
    this.onSignal?.(false);
  };

  private under(e: PointerEvent | MouseEvent): Pickable | undefined {
    const box = this.renderer.domElement.getBoundingClientRect();
    this.pointer.set(((e.clientX - box.left) / box.width) * 2 - 1, -((e.clientY - box.top) / box.height) * 2 + 1);
    this.ray.setFromCamera(this.pointer, this.camera);
    return this.pick?.(this.ray);
  }

  /** The figure under the pointer in this view: its name shows while it is there. */
  private hovered: Pickable | undefined;

  private readonly hover = (e: PointerEvent) => {
    const target = this.under(e);
    this.renderer.domElement.style.cursor = target ? "pointer" : "";
    if (target === this.hovered) return;
    this.hovered?.hover(false);
    target?.hover(true);
    this.hovered = target;
  };

  private readonly leave = () => {
    this.hovered?.hover(false);
    this.hovered = undefined;
  };

  private readonly click = (e: MouseEvent) => {
    this.under(e)?.poke();
  };

  /** Whether there is anything to draw into: a minimized window has no size. */
  get showing(): boolean {
    return this.host.clientWidth > 0;
  }

  private fit() {
    this.width = Math.max(1, this.host.clientWidth);
    this.height = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(this.width, this.height);
    // Frames the room as tight as the element's shape allows: the corners of the room's box, seen from
    // the camera, set the view.
    this.camera.updateMatrixWorld();
    const view = this.camera.matrixWorldInverse;
    let [minX, maxX, minY, maxY] = [Infinity, -Infinity, Infinity, -Infinity];
    for (const x of [-HALF_W, HALF_W]) {
      for (const z of [-HALF_D, HALF_D]) {
        for (const y of [LOW, HIGH]) {
          const p = point.set(x, y, z).applyMatrix4(view);
          [minX, maxX, minY, maxY] = [Math.min(minX, p.x), Math.max(maxX, p.x), Math.min(minY, p.y), Math.max(maxY, p.y)];
        }
      }
    }
    const perPixel = Math.max((maxX - minX) / this.width, (maxY - minY) / this.height) * 1.06;
    const [cx, cy] = [(minX + maxX) / 2, (minY + maxY) / 2];
    Object.assign(this.camera, {
      left: cx - (this.width * perPixel) / 2,
      right: cx + (this.width * perPixel) / 2,
      top: cy + (this.height * perPixel) / 2,
      bottom: cy - (this.height * perPixel) / 2,
    });
    this.camera.updateProjectionMatrix();
  }

  render(scene: Scene, tags: Set<Tag>) {
    this.renderer.render(scene, this.camera);
    this.place(tags);
  }

  /** Puts this view's element for every tag where its anchor falls; drops those of tags gone. */
  private place(tags: Set<Tag>) {
    for (const [tag, el] of this.elements) {
      if (!tags.has(tag)) {
        el.remove();
        this.elements.delete(tag);
      }
    }
    for (const tag of tags) {
      let el = this.elements.get(tag);
      if (!el) {
        el = document.createElement("div");
        el.style.position = "absolute";
        el.style.left = "0";
        el.style.top = "0";
        tag.fill(el);
        if (tag.onClick) {
          const onClick = tag.onClick;
          el.style.pointerEvents = "auto";
          el.style.cursor = "pointer";
          el.addEventListener("click", () => onClick());
        }
        if (tag.onHover) {
          const onHover = tag.onHover;
          el.addEventListener("pointerenter", () => onHover(true));
          el.addEventListener("pointerleave", () => onHover(false));
        }
        this.layer.append(el);
        this.elements.set(tag, el);
      }
      if (el.className !== tag.className) el.className = tag.className;
      if (el.dataset.value !== tag.value) {
        el.dataset.value = tag.value;
        el.style.setProperty("--value", tag.value || "0");
      }
      if (!tag.visible || !shown(tag.anchor)) {
        el.style.display = "none";
        continue;
      }
      el.style.display = "";
      tag.anchor.getWorldPosition(point).project(this.camera);
      const x = (point.x * 0.5 + 0.5) * this.width;
      const y = (-point.y * 0.5 + 0.5) * this.height;
      el.style.transform = `translate(${-100 * tag.center[0]}%, ${-100 * tag.center[1]}%) translate(${x}px, ${y}px)`;
      // Nearer words over farther ones, and bubbles over everything.
      el.style.zIndex = String(Math.round((1 - point.z) * 500) + (tag.raised ? 1000 : 0));
    }
  }

  dispose() {
    this.resize.disconnect();
    const canvas = this.renderer.domElement;
    this.leave();
    canvas.removeEventListener("pointermove", this.hover);
    canvas.removeEventListener("pointerleave", this.leave);
    canvas.removeEventListener("click", this.click);
    canvas.removeEventListener("webglcontextlost", this.lost);
    canvas.removeEventListener("webglcontextrestored", this.restored);
    this.pick = null;
    this.onSignal = null;
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
    this.layer.remove();
    this.elements.clear();
  }
}

/** Whether a tag's anchor is in the room and nothing it hangs from is hidden. */
function shown(anchor: Object3D): boolean {
  let node: Object3D | null = anchor;
  while (node) {
    if (!node.visible) return false;
    if (!node.parent) return node.type === "Scene";
    node = node.parent;
  }
  return false;
}

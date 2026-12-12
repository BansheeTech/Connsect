import type { Object3D } from "three";

// Words in the room (a figure's name, a bubble, the z's of a sleeper, a station's label) are HTML laid
// over the canvas. The room can be on screen twice, in the topic's side column and in a window of its
// own, and an element can only be in one place: so the room keeps each as a tag, a description, and
// every view draws its own element for it, at the point where the tag's anchor falls on its screen.

export class Tag {
  visible = true;
  /** A number the element's style can read as `--value`, such as how far a task has gone. */
  value = "";
  /** Set for a tag that answers a click: a figure's name. */
  onClick: (() => void) | null = null;
  /** Told when the pointer comes over the tag (true) and leaves it (false). */
  onHover: ((on: boolean) => void) | null = null;

  constructor(
    /** The point in the room it hangs from; it moves with whatever the anchor is attached to. */
    readonly anchor: Object3D,
    public className: string,
    /** Builds the element's content, once per view. */
    readonly fill: (el: HTMLElement) => void,
    /** Which point of the element sits on the anchor: 0.5, 0 is the middle of its top edge. */
    readonly center: [number, number] = [0.5, 0.5],
    /** Drawn above the tags around it, whatever their depth: for bubbles. */
    readonly raised = false,
  ) {}
}

"""A box of the PDF export that goes on over as many pages as its content needs.

reportlab's own way to put a background behind several flowables is a table of one cell, and a cell
taller than a page cannot be laid out: the whole document fails. Kept apart from export.py because
reportlab is only loaded when a PDF is asked for.
"""

from __future__ import annotations

from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.platypus import Flowable

UNBOUNDED = 10_000_000


class Box(Flowable):
    """Flowables one under another, with an optional fill, border or bar at their left. It splits where
    its content does, and each piece draws its own background. `pad` is left, top, right, bottom."""

    def __init__(
        self,
        content: list[Any],
        *,
        indent: float = 0,
        pad: tuple[float, float, float, float] = (0, 0, 0, 0),
        fill: str | None = None,
        border: str | None = None,
        bar: str | None = None,
        space_after: float = 0,
    ) -> None:
        super().__init__()
        self.content = content
        self.spaceAfter = space_after
        self._look: dict[str, Any] = {"indent": indent, "pad": pad, "fill": fill, "border": border, "bar": bar}
        self.indent, self.pad, self.fill, self.border, self.bar = indent, pad, fill, border, bar
        # What each flowable measures at `_inner` points of width, None until it is measured. A box over
        # many pages is split once per page, so the pieces inherit this instead of measuring it all again.
        self._inner: float | None = None
        self._heights: list[float | None] = [None] * len(content)

    def wrap(self, avail_w: float, avail_h: float) -> tuple[float, float]:
        left, top, right, bottom = self.pad
        self.width = avail_w
        inner = avail_w - self.indent - left - right
        if inner != self._inner:
            self._inner, self._heights = inner, [None] * len(self.content)
        self._places: list[tuple[float, float]] = []  # each flowable's top, from the content's, and height
        y = end = 0.0
        for i, f in enumerate(self.content):
            h = self._heights[i]
            if h is None:
                h = self._heights[i] = f.wrapOn(getattr(self, "canv", None), inner, UNBOUNDED)[1]
            y += f.getSpaceBefore() if i else 0
            self._places.append((y, h))
            end = y + h
            y = end + f.getSpaceAfter()
        self.height = top + end + bottom
        return avail_w, self.height

    def split(self, avail_w: float, avail_h: float) -> list[Any]:
        # reportlab leaves an Indenter out of the width it splits with, though not out of the one it has
        # just measured with, so that one counts.
        self.wrap(self.width or avail_w, avail_h)
        room = avail_h - self.pad[1] - self.pad[3]
        at = next((i for i, (y, h) in enumerate(self._places) if y + h > room), None)
        if at is None:
            return [self]
        left = room - self._places[at][0]
        parts = self.content[at].splitOn(getattr(self, "canv", None), self._inner, left) if left > 0 else []
        # A flowable asked to split is measured again even if it could not: reportlab's paragraphs then
        # forget their lines.
        self._heights[at] = None
        before, after = self._heights[:at], self._heights[at + 1:]
        if len(parts) > 1:
            return [self._piece([*self.content[:at], parts[0]], [*before, None]),
                    self._piece([*parts[1:], *self.content[at + 1:]], [None] * (len(parts) - 1) + after, self.spaceAfter)]
        if at:
            return [self._piece(self.content[:at], before),
                    self._piece(self.content[at:], [None, *after], self.spaceAfter)]
        return []  # nothing fits here: it starts on the next page

    def _piece(self, content: list[Any], heights: list[float | None], space_after: float = 0) -> Box:
        piece = Box(content, **self._look, space_after=space_after)
        piece._inner, piece._heights = self._inner, heights
        return piece

    def draw(self) -> None:
        c = self.canv
        left, top, *_ = self.pad
        if self.fill or self.border:
            c.saveState()
            if self.fill:
                c.setFillColor(HexColor(self.fill))
            if self.border:
                c.setStrokeColor(HexColor(self.border))
                c.setLineWidth(0.6)
            c.roundRect(self.indent, 0, self.width - self.indent, self.height, 4,
                        stroke=int(bool(self.border)), fill=int(bool(self.fill)))
            c.restoreState()
        if self.bar:
            c.saveState()
            c.setStrokeColor(HexColor(self.bar))
            c.setLineWidth(2)
            c.line(self.indent, 0, self.indent, self.height)
            c.restoreState()
        for f, (y, h) in zip(self.content, self._places, strict=True):
            f.drawOn(c, self.indent + left, self.height - top - y - h)

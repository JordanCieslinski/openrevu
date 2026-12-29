"""Selecting the text of a page as in a text editor. No Qt, and nothing here reads the PDF.

A page's text comes from the render process as lines in reading order: (direction, [(character, box), ...]),
in visual coordinates. A line that runs at a slant has a third item, the four corners of every character: its
upright boxes are far taller than the letters. A position is a number of characters from the start of the page.
"""
from __future__ import annotations

import math

LEVEL = 12          # how much a line level with the pointer is preferred, in line heights of sideways distance


def reading_order(lines):
    """The same lines, with those stacked above one another put top to bottom: a PDF keeps them in the order they
    were written. Only neighbours in that order that all share some width are moved, so columns stay apart, and a
    table written row by row stays row by row."""
    out, run, shared = [], [], None
    for line in lines:
        (dx, dy), chars = line[0], line[1]
        if not chars:
            continue
        x0, y0, x1, y1 = _union(box for _, box in chars)
        along = sorted((x0 * dx + y0 * dy, x1 * dx + y1 * dy))
        across = -(x0 + x1) / 2 * dy + (y0 + y1) / 2 * dx
        way = (round(dx, 2), round(dy, 2))
        if run and way == shared[0] and min(along[1], shared[2]) > max(along[0], shared[1]):
            shared = way, max(along[0], shared[1]), min(along[1], shared[2])
        else:
            out += [item for _, item in sorted(run, key=lambda r: r[0])]
            run, shared = [], (way, *along)
        run.append((across, line))
    return out + [item for _, item in sorted(run, key=lambda r: r[0])]


class PageText:
    def __init__(self, lines):
        lines = [line for line in lines if line[1]]
        self.lines = [(tuple(line[0]), list(line[1])) for line in lines]
        self._corners = [line[2] if len(line) > 2 else None for line in lines]
        self.starts, total = [], 0
        for _, chars in self.lines:
            self.starts.append(total)
            total += len(chars)
        self.count = total
        self._boxes = [_union(box for _, box in chars) for _, chars in self.lines]
        self._frames = []                  # (along from, along to, across from, across to) in each line's direction
        for (dx, dy), box, quads in zip((d for d, _ in self.lines), self._boxes, self._corners):
            x0, y0, x1, y1 = box               # exact for upright text, and much cheaper than every character
            corners = ([p for quad in quads for p in quad] if quads
                       else [(x0, y0), (x1, y0), (x0, y1), (x1, y1)])
            along = [x * dx + y * dy for x, y in corners]
            down = [-x * dy + y * dx for x, y in corners]
            self._frames.append((min(along), max(along), min(down), max(down)))

    def __bool__(self):
        return any(c.strip() for _, chars in self.lines for c, _ in chars)

    def _line_of(self, position):
        for n in range(len(self.lines) - 1, -1, -1):
            if position >= self.starts[n]:
                return n
        return 0

    def nearest_line(self, point):

        def far(n):
            along, down, height = self._off(n, point)
            if down <= height / 4:                    # level with the pointer: even well past its end
                return along
            return down * 4 + along + LEVEL * height
        return min(range(len(self.lines)), key=far)

    def _off(self, n, point):
        """How far a point is from line n, along it and across it, and the height of the line."""
        (dx, dy), _ = self.lines[n]
        u0, u1, v0, v1 = self._frames[n]
        u, v = point[0] * dx + point[1] * dy, -point[0] * dy + point[1] * dx
        return max(u0 - u, 0, u - u1), max(v0 - v, 0, v - v1), v1 - v0

    def _touches(self, point):
        """Whether a point is on or just beside some text."""
        along, down, height = self._off(self.nearest_line(point), point)
        return max(along, down) <= height / 2

    def position(self, point):
        """The position between characters nearest to a point."""
        if not self.lines:
            return 0
        n = self.nearest_line(point)
        (dx, dy), chars = self.lines[n]
        along = point[0] * dx + point[1] * dy
        passed = sum(1 for _, box in chars if (box[0] + box[2]) / 2 * dx + (box[1] + box[3]) / 2 * dy < along)
        return self.starts[n] + passed

    def _char_at(self, point):
        """(line, index in the line) of the character under or beside a point."""
        n = self.nearest_line(point)
        (dx, dy), chars = self.lines[n]
        along = point[0] * dx + point[1] * dy

        def far(i):
            box = chars[i][1]
            return abs((box[0] + box[2]) / 2 * dx + (box[1] + box[3]) / 2 * dy - along)
        return n, min(range(len(chars)), key=far)

    def word(self, point):
        """(start, end) of the word at a point; a mark or a space by itself. Nothing away from any text."""
        if not self.lines or not self._touches(point):
            return 0, 0
        n, i = self._char_at(point)
        chars = self.lines[n][1]

        def part(c):
            return c.isalnum() or c in "_'’"
        a, b = i, i + 1
        if part(chars[i][0]):
            while a > 0 and part(chars[a - 1][0]):
                a -= 1
            while b < len(chars) and part(chars[b][0]):
                b += 1
        return self.starts[n] + a, self.starts[n] + b

    def line(self, point):
        if not self.lines or not self._touches(point):
            return 0, 0
        n = self.nearest_line(point)
        return self.starts[n], self.starts[n] + len(self.lines[n][1])

    def _parts(self, start, end):
        """(line number, its selected characters) for every line the range touches."""
        for n, (_, chars) in enumerate(self.lines):
            a, b = max(start - self.starts[n], 0), min(end - self.starts[n], len(chars))
            if a < b:
                yield n, chars[a:b]

    def text(self, start, end):
        out, last = [], None
        for n, chars in self._parts(start, end):
            words = "".join(c for c, _ in chars).strip()
            if not words:
                continue
            if last is not None:
                out.append(" " if self._same_row(last, n) else "\n")
            out.append(words)
            last = n
        return "".join(out)

    def _same_row(self, first, second):
        """Whether two pieces stand on one line of the page, one after the other."""
        (dx, dy), _ = self.lines[first]
        if self.lines[second][0] != (dx, dy):
            return False
        a, b = self._boxes[first], self._boxes[second]
        across = [(box[0] + box[2]) / 2 * -dy + (box[1] + box[3]) / 2 * dx for box in (a, b)]
        height = abs((a[2] - a[0]) * dy) + abs((a[3] - a[1]) * dx)
        forward = (b[0] - a[0]) * dx + (b[1] - a[1]) * dy > 0
        return forward and abs(across[0] - across[1]) < height / 2

    def quads(self, start, end):
        """One quadrilateral per line: (upper left, upper right, lower left, lower right) as the text reads."""
        out = []
        for n, chars in self._parts(start, end):
            if not "".join(c for c, _ in chars).strip():
                continue
            dx, dy = self.lines[n][0]
            length = math.hypot(dx, dy) or 1.0
            dx, dy = dx / length, dy / length
            if self._corners[n]:
                first = max(start - self.starts[n], 0)
                corners = [p for quad in self._corners[n][first:first + len(chars)] for p in quad]
            else:
                corners = [(x, y) for _, (x0, y0, x1, y1) in chars for x in (x0, x1) for y in (y0, y1)]
            along = [x * dx + y * dy for x, y in corners]
            down = [-x * dy + y * dx for x, y in corners]
            u0, u1, v0, v1 = min(along), max(along), min(down), max(down)
            out.append(tuple((u * dx - v * dy, u * dy + v * dx) for u, v in ((u0, v0), (u1, v0), (u0, v1), (u1, v1))))
        return out

    def rects(self, start, end):
        """The upright box of the selected part of each line, for showing it: cheap enough for every pointer move."""
        out = []
        for n, chars in self._parts(start, end):
            if "".join(c for c, _ in chars).strip():
                whole = len(chars) == len(self.lines[n][1])
                out.append(self._boxes[n] if whole else _union(box for _, box in chars))
        return out


def _union(boxes):
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))

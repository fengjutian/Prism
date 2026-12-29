/* Adapted from Octop memoryAtlasLayout.ts (ba107b30)
MIT License

Copyright (c) 2026 Octop

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
import type {Memory, MemoryReviewItem} from "../../types";
export type AtlasEntry = {
  id: string;
  topic: string;
  name: string;
  source: string;
  item: Memory | MemoryReviewItem;
};
export type Point = {x: number; y: number};
type Box = Point & {w: number; h: number};
export const CARD = {w: 202, h: 112};
export const HUB = {w: 174, h: 48};
export type AtlasGroup = Box & {
  id: string;
  name: string;
  hub: Point;

  cards: (Point & {record: AtlasEntry; tilt: number})[];
};

// Open on readable cards. A separate fit-to-content camera handles the overview.
export function openingAtlasCamera(
  atlas: {groups: AtlasGroup[]; w: number; h: number},
  viewport: {w: number; h: number},
) {
  const k = 0.82;
  const group = atlas.groups.reduce<AtlasGroup | undefined>(
    (best, item) => (item.cards.length > (best?.cards.length ?? 0) ? item : best),
    undefined,
  );
  const card = group?.cards[0];
  if (!group || !card) return undefined;

  function place(view: number, extent: number, hub: number, point: number, cardSize: number) {
    if (extent * k <= view) return (view - extent * k) / 2;
    // Include the hub when there is space, keeping the opening card inside the viewport.
    const room = Math.max(0, (view - cardSize * k) / 2 - 12);
    const towardHub = Math.max(-room, Math.min(room, ((hub - point) * k) / 2));
    const offset = view / 2 - point * k - towardHub;
    return Math.max(view - extent * k, Math.min(0, offset));
  }

  return {
    k,
    x: place(viewport.w, atlas.w, group.x + group.hub.x, group.x + card.x, CARD.w),
    y: place(viewport.h, atlas.h, group.y + group.hub.y, group.y + card.y, CARD.h),
  };
}

function cardPositions(n: number) {
  const points: Point[] = [];
  // Expand outward in hexagonal rings. Even a partly filled ring is balanced around the topic.
  for (let ring = 1; points.length < n; ring++) {
    const slots: Point[] = [];
    let q = ring,
      r = 0;
    for (const [dq, dr] of [
      [0, -1],
      [-1, 0],
      [-1, 1],
      [0, 1],
      [1, 0],
      [1, -1],
    ]) {
      for (let side = 0; side < ring; side++) {
        slots.push({x: (q + r * 0.5) * 224, y: r * 139});
        q += dq;
        r += dr;
      }
    }
    const count = Math.min(slots.length, n - points.length);
    for (let i = 0; i < count; i++) points.push(slots[Math.floor((i * slots.length) / count)]);
  }
  return points;
}

export function layoutAtlas(records: AtlasEntry[], aspect: number) {
  const grouped = new Map<string, AtlasEntry[]>();
  for (const record of records) {
    const group = grouped.get(record.topic);
    if (group) group.push(record);
    else grouped.set(record.topic, [record]);
  }
  const groups: AtlasGroup[] = Array.from(grouped, ([id, items]) => {
    const points = cardPositions(items.length);
    let x0 = -HUB.w / 2 - 10,
      y0 = -HUB.h / 2 - 10,
      x1 = -x0,
      y1 = -y0;
    for (const {x, y} of points) {
      x0 = Math.min(x0, x - CARD.w / 2 - 7);
      x1 = Math.max(x1, x + CARD.w / 2 + 7);
      y0 = Math.min(y0, y - CARD.h / 2 - 7);
      y1 = Math.max(y1, y + CARD.h / 2 + 7);
    }
    const hub = {x: -x0, y: -y0};
    return {
      id,
      name: items[0].name,
      x: 0,
      y: 0,
      w: x1 - x0,
      h: y1 - y0,
      hub,
      cards: items.map((record, i) => ({
        record,
        x: hub.x + points[i].x,
        y: hub.y + points[i].y,
        tilt: (((i * 7 + id.length) % 9) - 4) * 0.85,
      })),
    };
  }).sort((a, b) => b.h - a.h || b.w - a.w || a.id.localeCompare(b.id));
  const gutter = 38;
  const target = Math.sqrt(groups.reduce((area, g) => area + (g.w + gutter) * (g.h + gutter), 0) * aspect);
  // Fill gaps beside tall topic clusters, then choose the arrangement that best fits this viewport.
  let bestScore = Infinity;
  let best = {
    groups,
    w: 1,
    h: 1,
    count: groups.reduce((n, g) => n + g.cards.length, 0),
  };
  const widest = groups.reduce((max, g) => Math.max(max, g.w + gutter), 1);
  for (const factor of [0.88, 1, 1.16, 1.36]) {
    const width = Math.max(widest, target * factor),
      step = Math.max(16, width / 72);
    const heights = Array<number>(Math.ceil(width / step)).fill(0);
    let usedW = 0,
      usedH = 0;
    const packed = groups.map((g) => {
      const span = Math.min(heights.length, Math.ceil((g.w + gutter) / step));
      let col = 0,
        y = Infinity;
      for (let left = 0; left <= heights.length - span; left++) {
        const floor = Math.max(...heights.slice(left, left + span));
        if (floor < y) {
          col = left;
          y = floor;
          if (!y) break;
        }
      }
      const x = col * step;
      heights.fill(y + g.h + gutter, col, col + span);
      usedW = Math.max(usedW, x + g.w);
      usedH = Math.max(usedH, y + g.h);
      return {...g, x, y};
    });
    const score = Math.max(usedW / aspect, usedH);
    if (score < bestScore) {
      bestScore = score;
      best = {
        ...best,
        groups: packed,
        w: Math.max(1, usedW),
        h: Math.max(1, usedH),
      };
    }
  }
  return best;
}

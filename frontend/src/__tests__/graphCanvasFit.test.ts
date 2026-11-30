import { describe, expect, it } from "vitest";
import { fitView } from "../components/GraphCanvas";

// DEF-52 (second half, found by the master's browser check at 1360 px): the fitted graph left room only for the legend,
// so a node label could lie under «Сбросить расположение» / zoom in the bottom-right corner of the map.
const bounds = { minX: 0, minY: 0, maxX: 600, maxY: 400 };
const size = { w: 700, h: 500 };
const controls = { w: 220, h: 96 };

function screenBox(v: { x: number; y: number; k: number }) {
  return { right: v.x + v.k * bounds.maxX, bottom: v.y + v.k * bounds.maxY };
}

describe("fitView keeps the graph clear of the map controls (DEF-52)", () => {
  it("without the reserve the graph reaches under the bottom-right controls (the defect)", () => {
    const box = screenBox(fitView(bounds, size));
    expect(box.right > size.w - controls.w && box.bottom > size.h - controls.h).toBe(true);
  });

  it("with the controls reserved the graph never enters their corner", () => {
    const box = screenBox(fitView(bounds, size, { w: 0, h: 0 }, controls));
    const clearOfCorner = box.right <= size.w - controls.w || box.bottom <= size.h - controls.h;
    expect(clearOfCorner).toBe(true);
  });

  it("the legend reserve and the controls reserve work together", () => {
    const legend = { w: 260, h: 120 };
    const v = fitView(bounds, size, legend, controls);
    const box = screenBox(v);
    expect(box.right <= size.w - controls.w || box.bottom <= size.h - controls.h).toBe(true);
    expect(v.k).toBeGreaterThan(0);
  });
});

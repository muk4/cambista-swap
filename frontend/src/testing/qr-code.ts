import jsQr from "jsqr";

const SCALE = 4;

type Point = [number, number];

function outlines(path: string): Point[][] {
  return path
    .split("Z")
    .filter((outline) => outline !== "")
    .map((outline) =>
      outline
        .slice(1)
        .split("L")
        .map((point) => point.split(" ").map(Number) as Point),
    );
}

function winding(shapes: Point[][], x: number, y: number): number {
  let turns = 0;

  for (const shape of shapes) {
    for (const [index, [fromX, fromY]] of shape.entries()) {
      const [toX, toY] = shape[(index + 1) % shape.length] as Point;
      const isCrossed = fromY <= y !== toY <= y && fromX + ((y - fromY) / (toY - fromY)) * (toX - fromX) > x;

      turns += isCrossed ? Math.sign(toY - fromY) : 0;
    }
  }

  return turns;
}

function colour(element: Element): number[] {
  const hex = element.getAttribute("fill")?.slice(1) ?? "";

  return [0, 2, 4].map((start) => Number.parseInt(hex.slice(start, start + 2), 16));
}

export function scan(picture: Element): string | undefined {
  const [left = 0, top = 0, width = 0, height = 0] = picture.getAttribute("viewBox")?.split(" ").map(Number) ?? [];
  const paper = picture.querySelector("rect") as Element;
  const ink = picture.querySelector("path") as Element;
  const shapes = outlines(ink.getAttribute("d") ?? "");
  const pixels = new Uint8ClampedArray(width * SCALE * height * SCALE * 4).fill(255);

  for (let row = 0; row < height * SCALE; row++) {
    for (let column = 0; column < width * SCALE; column++) {
      const isInk = winding(shapes, left + (column + 0.5) / SCALE, top + (row + 0.5) / SCALE) !== 0;

      pixels.set(colour(isInk ? ink : paper), (row * width * SCALE + column) * 4);
    }
  }

  return jsQr(pixels, width * SCALE, height * SCALE, { inversionAttempts: "dontInvert" })?.data;
}

export function quietZone(picture: Element): number {
  const [left = 0, top = 0, width = 0, height = 0] = picture.getAttribute("viewBox")?.split(" ").map(Number) ?? [];
  const points = outlines(picture.querySelector("path")?.getAttribute("d") ?? "").flat();
  const [xs, ys] = [points.map(([x]) => x), points.map(([, y]) => y)];

  return Math.min(Math.min(...xs) - left, Math.min(...ys) - top, left + width - Math.max(...xs), top + height - Math.max(...ys));
}

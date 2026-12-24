import jsQr from "jsqr";

const SCALE = 4;
const BEHIND = [0, 0, 0];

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

function covers(paper: Element, x: number, y: number): boolean {
  const [left = 0, top = 0, width = 0, height = 0] = ["x", "y", "width", "height"].map((name) => Number(paper.getAttribute(name)));

  return x > left && x < left + width && y > top && y < top + height;
}

function modules(picture: Element, side: number): number[][] {
  const [left = 0, top = 0] = picture.getAttribute("viewBox")?.split(" ").map(Number) ?? [];
  const paper = picture.querySelector("rect") as Element;
  const ink = picture.querySelector("path") as Element;
  const shapes = outlines(ink.getAttribute("d") ?? "");

  if (!shapes.flat(2).every(Number.isInteger)) {
    throw new Error("The edges of the code are not on its grid");
  }

  return Array.from({ length: side * side }, (_, place) => {
    const [x, y] = [left + (place % side) + 0.5, top + Math.floor(place / side) + 0.5];

    if (winding(shapes, x, y) !== 0) {
      return colour(ink);
    }

    return covers(paper, x, y) ? colour(paper) : BEHIND;
  });
}

export function scan(picture: Element): string | undefined {
  const side = Number(picture.getAttribute("viewBox")?.split(" ")[2]);
  const drawn = modules(picture, side);
  const pixels = new Uint8ClampedArray((side * SCALE) ** 2 * 4).fill(255);

  for (let row = 0; row < side * SCALE; row++) {
    for (let column = 0; column < side * SCALE; column++) {
      pixels.set(drawn[Math.floor(row / SCALE) * side + Math.floor(column / SCALE)] as number[], (row * side * SCALE + column) * 4);
    }
  }

  return jsQr(pixels, side * SCALE, side * SCALE, { inversionAttempts: "dontInvert" })?.data;
}

export function quietZone(picture: Element): number {
  const [left = 0, top = 0, width = 0, height = 0] = picture.getAttribute("viewBox")?.split(" ").map(Number) ?? [];
  const points = outlines(picture.querySelector("path")?.getAttribute("d") ?? "").flat();
  const [xs, ys] = [points.map(([x]) => x), points.map(([, y]) => y)];

  return Math.min(Math.min(...xs) - left, Math.min(...ys) - top, left + width - Math.max(...xs), top + height - Math.max(...ys));
}

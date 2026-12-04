export interface Point {
  x: number;
  y: number;
}

export function distance(a: Point, b: Point): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export class Box {
  constructor(public width: number) {}

  label = (prefix: string): string => `${prefix}${this.width}`;

  area(): number {
    return this.width * this.width;
  }
}

export class FancyBox extends Box implements Point {
  x = 0;
  y = 0;
}

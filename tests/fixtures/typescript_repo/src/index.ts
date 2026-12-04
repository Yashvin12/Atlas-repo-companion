import { Box, distance } from "./util";

export const scale = (value: number, factor: number): number => value * factor;

export const load = async (value: number): Promise<number> => value;

export const single = value => value;

export function measure(size: number): number {
  const box = new Box(size);
  return distance({ x: 0, y: 0 }, { x: box.area(), y: scale(size, 2) });
}

function hidden(value: number): number {
  return value;
}

export default function main(): number {
  return measure(4);
}

export { scale as resize, hidden };

program.command("build").action(main);
cli.command("lint");

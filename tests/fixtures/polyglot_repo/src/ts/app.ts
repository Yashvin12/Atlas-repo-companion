export function shared(value: number): number {
  return value + 1;
}

export function ts_helper(value: number): number {
  return shared(value);
}

export function calls_py(): number {
  return py_only(1);
}

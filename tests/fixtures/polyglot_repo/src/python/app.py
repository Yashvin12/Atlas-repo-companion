def shared(value: int) -> int:
    return value + 1


def py_only(value: int) -> int:
    return shared(value)


def calls_ts() -> int:
    return ts_helper(1)

"""Utility helpers for the Python fixture."""


def helper(value: int) -> int:
    return value + 1


class Counter:
    def __init__(self, start: int = 0) -> None:
        self.value = start

    async def increment(self, by: int = 1) -> int:
        self.value += by
        return self.value

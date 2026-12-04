"""Demo application for the Python fixture."""

from __future__ import annotations

from fastapi import FastAPI
import typer

from util import Counter, helper

app = FastAPI()
cli = typer.Typer()

__all__ = ["add", "run"]


def add(a: int, b: int) -> int:
    return helper(a) + b


def level4() -> int:
    return 1


def level3() -> int:
    return level4()


def level2() -> int:
    return level3()


def level1() -> int:
    return level2()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@cli.command()
def run(count: int = 1) -> int:
    total = add(count, 2)
    counter = Counter(total)
    return counter.value + level1()


def main() -> int:
    return run(3)

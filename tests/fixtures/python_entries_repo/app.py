import argparse

import click
from flask import Flask

app = Flask(__name__)


@click.command()
def hello() -> None:
    pass


@click.group()
def group() -> None:
    pass


def serve_cmd() -> int:
    return 0


@app.route("/items", methods=["POST", "GET"])
def items() -> str:
    return "ok"


@app.route("/ping")
def ping() -> str:
    return "pong"


parser = argparse.ArgumentParser()
subparsers = parser.add_subparsers()
serve = subparsers.add_parser("serve")
serve.set_defaults(func=serve_cmd)

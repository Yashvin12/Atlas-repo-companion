import argparse

import click


@click.command()
def hello() -> None:
    pass


@click.group()
def group() -> None:
    pass


def serve_cmd() -> int:
    return 0


parser = argparse.ArgumentParser()
subparsers = parser.add_subparsers()
serve = subparsers.add_parser("serve")
serve.set_defaults(func=serve_cmd)

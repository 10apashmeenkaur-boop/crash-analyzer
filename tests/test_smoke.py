"""Smoke tests for the crashcat package skeleton."""

from crashcat import __version__
from crashcat.cli import build_parser


def test_version_is_set() -> None:
    assert __version__


def test_cli_parser_builds() -> None:
    parser = build_parser()
    assert parser.prog == "crashcat"

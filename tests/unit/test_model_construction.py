"""Table models in `src` are built with `model_validate`, never by calling them.

Table models skip Pydantic validation in `__init__`, so a direct call stores
whatever it is given.
"""

import ast
from pathlib import Path

import pytest
from sqlmodel import SQLModel

import aimbat.models  # noqa: F401

SRC = Path(__file__).parents[2] / "src" / "aimbat"

TABLE_MODELS = frozenset(
    mapper.class_.__name__ for mapper in SQLModel._sa_registry.mappers
)


def direct_constructions(path: Path) -> list[tuple[int, str]]:
    """Return the line and name of each direct call of a table model in `path`."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else None
        )
        if name in TABLE_MODELS:
            found.append((node.lineno, name))
    return found


def _files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def test_table_models_are_known() -> None:
    assert {"AimbatPhase", "AimbatPick", "AimbatSeismogram"} <= TABLE_MODELS


@pytest.mark.parametrize("path", _files(), ids=lambda p: str(p.relative_to(SRC)))
def test_no_direct_construction(path: Path) -> None:
    assert direct_constructions(path) == []

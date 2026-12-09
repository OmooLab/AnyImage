"""AnyImage repository maintenance commands."""

import tomllib
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def project_config():
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as file:
        return tomllib.load(file)

import shutil
from pathlib import Path

import urllib.request

import pytest

from harness.config import Catalog, Project, load_catalog, load_project

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def catalog() -> Catalog:
    return load_catalog(FIXTURES / "catalog")


@pytest.fixture
def project() -> Project:
    return load_project(FIXTURES / "project")


@pytest.fixture
def project_copy(tmp_path) -> Path:
    """A copy of the fixture project to break."""
    return Path(shutil.copytree(FIXTURES / "project", tmp_path / "project"))


@pytest.fixture
def catalog_copy(tmp_path) -> Path:
    """A copy of the fixture catalog to break."""
    return Path(shutil.copytree(FIXTURES / "catalog", tmp_path / "catalog"))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test reaches Seqera, Synapse or GitHub; a schema fetch gets a schema with no columns."""
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to reach the network")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr("harness.launch.fetch_json", lambda url: {"items": {}})

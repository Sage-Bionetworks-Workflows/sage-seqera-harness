"""Finds the catalog a project pins, fetching and caching it, and refuses one too new for this harness."""

import shutil
import subprocess
import tempfile
from importlib.metadata import version
from pathlib import Path

import yaml
from packaging.version import InvalidVersion, Version

from harness.config import Catalog, ConfigError, Project, load_catalog, read_yaml

CACHE = Path.home() / ".cache" / "sage-seqera-harness" / "catalog"


class CatalogTooNew(Exception):
    pass


def installed_version() -> str:
    return version("sage-seqera-harness")


def locate(project: Project, catalog_dir: Path | None = None, cache: Path = CACHE) -> Path:
    """`--catalog DIR` when given; otherwise the project's pinned tag, shallow-cloned into the cache
    on first use. A tag never moves, so a cached copy never goes stale."""
    if catalog_dir is not None:
        return catalog_dir
    dest = cache / project.catalog.ref
    if (dest / "catalog.yml").is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        clone = Path(tmp) / "catalog"
        result = subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", "--branch", project.catalog.ref,
             project.catalog.repository, str(clone)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise ConfigError([
                f"project.yml: cannot fetch the catalog {project.catalog.repository} at "
                f"{project.catalog.ref}: {result.stderr.strip()}"
            ])
        shutil.rmtree(dest, ignore_errors=True)
        clone.rename(dest)
    return dest


def load(root: Path, harness: str | None = None) -> Catalog:
    """Loads a catalog, refusing one whose `catalog.yml` names a newer harness than this one. The
    version is checked first, since a newer catalog may hold fields this harness does not know."""
    try:
        needs = str(read_yaml(root / "catalog.yml")["harness"])
    except (OSError, TypeError, KeyError, yaml.YAMLError):
        raise ConfigError([f"{root / 'catalog.yml'}: missing, or names no harness version"])
    have = harness or installed_version()
    try:
        too_new = Version(needs) > Version(have)
    except InvalidVersion:
        raise ConfigError([f"{root / 'catalog.yml'}: harness {needs} is not a version"])
    if too_new:
        raise CatalogTooNew(
            f"the catalog at {root} needs sage-seqera-harness {needs} or later; "
            f"this is {have}. Move the project's harness pin."
        )
    return load_catalog(root)

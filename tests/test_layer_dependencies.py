"""Keep the layers pointing the way the architecture diagram draws them."""
import ast
from pathlib import Path

import pytest


pytestmark = pytest.mark.unit

PACKAGE = Path(__file__).resolve().parent.parent / "terravault"

# What each part may import from the rest of the package. The API and the CLI put
# the parts together, so they may import everything and are not listed.
ALLOWED = {
    "config": set(),
    "domain": {"config"},
    "application": {"config", "domain", "metrics"},
    "infrastructure": {"config", "domain"},
    "metrics": {"domain"},
}


def _imported_parts(path: Path) -> set[str]:
    """Return the first package segment of every import inside terravault."""
    package = ("terravault", *path.relative_to(PACKAGE).parts[:-1])
    parts = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            module = ".".join((*base, *filter(None, [node.module])))
            names = [f"{module}.{alias.name}" for alias in node.names]
        # A bare "import terravault" counts too: the package root exports the adapters.
        parts.update(
            name.partition(".")[2].partition(".")[0] or "terravault"
            for name in names if name.partition(".")[0] == "terravault"
        )
    return parts


@pytest.mark.parametrize("statement", [
    "import terravault as tv",
    "from terravault import HCLParser",
    "from .. import infrastructure",
    "from ..infrastructure.parser import HCLParser",
])
def test_outward_imports_are_seen_in_every_form(tmp_path, monkeypatch, statement):
    monkeypatch.setattr(f"{__name__}.PACKAGE", tmp_path)
    module = tmp_path / "application" / "scanner.py"
    module.parent.mkdir()
    module.write_text(f"def scan():\n    {statement}\n", encoding="utf-8")

    assert not _imported_parts(module) <= ALLOWED["application"]


@pytest.mark.parametrize("part", sorted(ALLOWED))
def test_part_imports_only_what_the_diagram_allows(part):
    root = PACKAGE / part
    files = sorted(root.rglob("*.py")) if root.is_dir() else [root.with_suffix(".py")]

    assert files
    for path in files:
        assert _imported_parts(path) <= ALLOWED[part] | {part}, path.name

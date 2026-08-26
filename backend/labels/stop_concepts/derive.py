"""Turns GraphSense's taxonomy into the stop concept list.

Reads concepts.yaml, keeps every concept that reaches one of the stop
roots by following `broader`, and writes stop_concepts.json, which is
what lookup.py reads. Run it after changing STOP_ROOTS or after taking
a new copy of the taxonomy:

    python -m backend.labels.stop_concepts.derive

Needs PyYAML, which nothing at query time does.
"""

import hashlib
import json
from pathlib import Path

import yaml

# Money reaching either of these has stopped being traceable as the same
# money: a service takes custody of it, mixing commingles it with other
# people's. Mixing is a behaviour rather than a service, so it is a root
# of its own and not reachable from `service`.
STOP_ROOTS = ("service", "mixing")

_FOLDER = Path(__file__).parent
_TAXONOMY = _FOLDER / "vendor" / "concepts.yaml"
_OUTPUT = _FOLDER / "stop_concepts.json"

_SCHEME_KEY = "scheme"


def derive(taxonomy: Path = _TAXONOMY) -> dict:
    """The whole stop_concepts.json payload, as a dict."""
    concepts = _read_taxonomy(taxonomy)
    broader = _broader(concepts)
    stopping = _stopping(broader, concepts.keys() - {_SCHEME_KEY})
    return {
        "source": _source(taxonomy, concepts),
        "stop_roots": list(STOP_ROOTS),
        "tree": _tree(None, stopping, broader),
        "aliases": _aliases(concepts, stopping),
    }


def _read_taxonomy(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _broader(concepts: dict) -> dict[str, str]:
    """Each concept and the concept above it, skipping the ones at the top."""
    parents = {}
    for name, body in concepts.items():
        if name == _SCHEME_KEY:
            continue
        parent = body.get("broader")
        if parent is None:
            continue
        if not isinstance(parent, str):
            raise ValueError(f"{name}: expected one broader concept, got {parent!r}")
        parents[name] = parent
    return parents


def _stopping(broader: dict[str, str], names: set[str]) -> set[str]:
    """Every concept that ends a trace: the roots and all beneath them.

    A root that upstream has renamed would otherwise take its whole
    subtree out of the list without anything looking wrong.
    """
    missing = [root for root in STOP_ROOTS if root not in names]
    if missing:
        raise ValueError(f"Stop roots absent from the taxonomy: {missing}")
    return {name for name in broader if _reaches_root(name, broader)} | set(STOP_ROOTS)


def _reaches_root(name: str, broader: dict[str, str]) -> bool:
    """Whether walking up from a concept arrives at a stop root."""
    seen = set()
    while name in broader:
        name = broader[name]
        if name in STOP_ROOTS:
            return True
        if name in seen:
            raise ValueError(f"Cycle in broader above {name}")
        seen.add(name)
    return False


def _tree(parent: str | None, stopping: set[str], broader: dict[str, str]) -> dict:
    """The stopping concepts nested the way the taxonomy nests them."""
    children = sorted(
        name
        for name in stopping
        if (broader.get(name) if broader.get(name) in stopping else None) == parent
    )
    return {name: _tree(name, stopping, broader) for name in children}


def _aliases(concepts: dict, stopping: set[str]) -> dict[str, str]:
    """Second spellings, for concepts whose `id` differs from its key.

    Upstream has one of these and it looks like a typo. Which spelling
    the tag API returns is unknown, so both are treated as stopping: a
    spelling we fail to recognise stops nothing and says nothing.
    """
    return {
        body["id"]: name
        for name, body in concepts.items()
        if name != _SCHEME_KEY
        and name in stopping
        and body.get("id") not in (None, name)
    }


def _source(taxonomy: Path, concepts: dict) -> dict:
    """Which copy of the taxonomy this was derived from.

    No timestamp: rerunning on an unchanged taxonomy has to produce an
    unchanged file, or every rerun shows up as a diff and the test that
    compares the two stops meaning anything.
    """
    scheme = concepts.get(_SCHEME_KEY, {})
    return {
        "file": taxonomy.name,
        "sha256": hashlib.sha256(taxonomy.read_bytes()).hexdigest(),
        "taxonomy_version": str(scheme.get("version", "")),
        "taxonomy_lastmod": str(scheme.get("lastmod", "")),
    }


def main() -> None:
    payload = derive()
    with open(_OUTPUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {_OUTPUT}")
    print(f"  roots    {', '.join(payload['stop_roots'])}")
    print(f"  concepts {_count(payload['tree'])}")
    print(f"  aliases  {len(payload['aliases'])}")


def _count(tree: dict) -> int:
    return len(tree) + sum(_count(children) for children in tree.values())


if __name__ == "__main__":
    main()

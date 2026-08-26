"""Answers whether a concept ends a trace.

Reads stop_concepts.json, which derive.py wrote from the taxonomy. The
hierarchy was flattened when that file was written, so a lookup here is
a set membership test and never walks anything.

    python -m backend.labels.stop_concepts.lookup

prints the list as it stands.
"""

import json
from functools import lru_cache
from pathlib import Path

_RULE = Path(__file__).parent / "stop_concepts.json"


def is_stop_concept(concept: str) -> bool:
    """Whether a label carrying this concept ends the trace."""
    return concept in stop_concepts()


@lru_cache(maxsize=1)
def stop_concepts() -> frozenset[str]:
    """Every concept that ends a trace, both spellings of the ones that
    have two."""
    rule = _rule()
    names: set[str] = set(rule["aliases"])
    _collect(rule["tree"], names)
    return frozenset(names)


def _collect(tree: dict, names: set[str]) -> None:
    for name, children in tree.items():
        names.add(name)
        _collect(children, names)


@lru_cache(maxsize=1)
def _rule() -> dict:
    if not _RULE.exists():
        raise FileNotFoundError(
            f"{_RULE} is missing. Run: python -m backend.labels.stop_concepts.derive"
        )
    with open(_RULE, encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    rule = _rule()
    _print(rule["tree"], 0)
    for alias, name in sorted(rule["aliases"].items()):
        print(f"{alias}  (second spelling of {name})")
    spellings = len(stop_concepts())
    concepts = spellings - len(rule["aliases"])
    print(f"\n{concepts} concepts stop a trace, from "
          f"{', '.join(rule['stop_roots'])}, recognised under "
          f"{spellings} spellings")


def _print(tree: dict, depth: int) -> None:
    for name, children in tree.items():
        print("  " * depth + name)
        _print(children, depth + 1)


if __name__ == "__main__":
    main()

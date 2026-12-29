"""What the README tells a site to write is run, and its table of what a
policy is told is compared with what a policy is told."""

import re
from pathlib import Path

import pytest

from test_policy import WRITES

README = Path(__file__).parent.parent / "README.md"
TEXT = README.read_text(encoding="utf-8") if README.exists() else ""

pytestmark = pytest.mark.skipif(not TEXT, reason="README.md is not beside the tests")


def section(title: str) -> str:
    return re.split(r"^## ", TEXT.split(f"## {title}\n", 1)[1], maxsplit=1, flags=re.M)[0]


def test_the_example_of_a_policy_passes_the_test_printed_beside_it():
    policy, its_test = re.findall(r"```python\n(.*?)```", section("Site policy"), re.S)
    example: dict = {}
    exec(policy + its_test, example)  # noqa: S102 - our own text
    (name,) = [n for n in example if n.startswith("test_")]
    example[name]()


def told() -> dict[str, set]:
    """The table of the README: the names that each event is passed. What a
    cell says of a flag or a value beside them is no name."""
    rows = re.findall(r"^\| (`[a-z]+\.[a-z-]+`[^|]*) \| (.*) \|$", section("Site policy"), re.M)
    names = {event: set(re.findall(r"`([a-z_]+)`", cell))
             for events, cell in rows for event in re.findall(r"`([a-z]+\.[a-z-]+)`", events)}
    assert names, "the table was not found"
    return names


def test_the_table_of_what_a_policy_is_told_leaves_nothing_out():
    documented = told()
    missing = {event: sorted(set(keys) - documented.get(event, set()))
               for event, _, _, _, keys in WRITES if set(keys) - documented.get(event, set())}
    assert missing == {}

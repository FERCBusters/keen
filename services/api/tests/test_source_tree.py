"""The source tree names each module KEEN runs once, however mosp is installed.

Source contracts collect modules by name, so two modules under one name would
leave one of them unscanned, and which one would depend on where mosp sits
beside KEEN's code.
"""

from tests.source_tree import ROOTS, SOURCES, name_in


def test_every_module_has_its_own_name():
    paths = sorted(SOURCES.rglob("*.py"))
    names = [name_in(path, SOURCES).as_posix() for path in paths]
    assert len(set(names)) == len(paths)


def test_a_mosp_module_keeps_its_name_unless_keen_has_one_of_that_name():
    app, mosp = ROOTS
    assert name_in(mosp / "security" / "regex.py", SOURCES).as_posix() == (
        "security/regex.py"
    )
    assert name_in(mosp / "security" / "permissions.py", SOURCES).as_posix() == (
        "mosp/security/permissions.py"
    )
    assert name_in(app / "security" / "permissions.py", SOURCES).as_posix() == (
        "security/permissions.py"
    )

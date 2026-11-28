"""A release tag must match the version declared by the package."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_release import check, is_prerelease, moves_latest, package_versions  # noqa: E402

from agent_memory import __version__  # noqa: E402


def test_versions_agree():
    assert package_versions() == [__version__, __version__]
    assert check(None) == __version__ and check(f"v{__version__}") == __version__


@pytest.mark.parametrize("tag", ["v9.9.9", __version__, f"v{__version__}.post1"])
def test_wrong_tag_is_refused(tag):
    with pytest.raises(SystemExit):
        check(tag)


def test_mismatched_files_are_refused(tmp_path):
    (tmp_path / "src/agent_memory").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('version = "1.0.0"\n')
    (tmp_path / "src/agent_memory/__init__.py").write_text('__version__ = "1.0.1"\n')
    with pytest.raises(SystemExit):
        check(None, tmp_path)


def test_prerelease_detection():
    assert all(is_prerelease(v) for v in ("0.1.0.dev0", "0.9.0", "1.0.0rc1", "2.0.0a1"))
    assert not is_prerelease("1.0.0")


@pytest.mark.parametrize("version,tags,expected", [
    ("0.1.0", ["v0.1.0"], True),
    ("0.2.0", ["v0.1.0", "v0.2.0"], True),
    ("0.10.0", ["v0.9.9", "v0.10.0"], True),
    ("0.1.1", ["v0.1.0", "v0.2.0", "v0.1.1"], False),  # fix to an older line
    ("0.2.0.dev0", ["v0.1.0"], False),
    ("1.0.0rc1", [], False),
    ("0.3.0", ["v0.1.0", "v0.4.0.dev0", "not-a-version"], True),
])
def test_latest_only_moves_forward_to_plain_versions(version, tags, expected):
    assert moves_latest(version, tags) is expected

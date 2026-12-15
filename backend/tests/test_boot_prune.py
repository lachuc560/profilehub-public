"""One version per distribution inside a bundle that was upgraded in place (item 3)."""
from __future__ import annotations

from pathlib import Path

from profilehub.boot import prune_stale_distributions


def _dist(root: Path, name: str, version: str) -> Path:
    d = root / f"{name}-{version}.dist-info"
    d.mkdir(parents=True)
    (d / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n")
    return d


def test_the_newer_metadata_wins_and_the_older_one_is_deleted(tmp_path):
    keep = _dist(tmp_path, "pywebview", "6.2.1")
    stale = _dist(tmp_path, "pywebview", "2.1")
    also = _dist(tmp_path, "psycopg_binary", "3.3.9")
    other = _dist(tmp_path, "psycopg-binary", "3.3.8")

    removed = prune_stale_distributions(tmp_path)

    assert keep.is_dir() and also.is_dir()
    assert not stale.exists() and not other.exists()
    assert sorted(removed) == ["psycopg-binary-3.3.8.dist-info", "pywebview-2.1.dist-info"]


def test_a_single_version_is_left_alone(tmp_path):
    keep = _dist(tmp_path, "fastapi", "1.10.0")
    assert prune_stale_distributions(tmp_path) == []
    assert keep.is_dir()


def test_two_majors_compare_numerically_not_as_strings(tmp_path):
    keep = _dist(tmp_path, "webview", "10.0.0")
    stale = _dist(tmp_path, "webview", "9.9.9")
    prune_stale_distributions(tmp_path)
    assert keep.is_dir() and not stale.exists()


def test_a_missing_directory_is_not_an_error(tmp_path):
    assert prune_stale_distributions(tmp_path / "nope") == []

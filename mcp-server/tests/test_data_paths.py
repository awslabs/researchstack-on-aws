"""Tests for core/data_paths.py — the bundled-first / repo-root-fallback resolver."""

from pathlib import Path

import core.data_paths as dp


class TestRepoFallback:
    def test_templates_falls_back_to_repo_root(self, monkeypatch, tmp_path):
        # No bundled dir → falls back to repo-root layout
        monkeypatch.setattr(dp, "_BUNDLED_ROOT", tmp_path / "nonexistent")
        result = dp.resolve_data_dir("templates")
        assert result == dp._REPO_ROOT / "templates"

    def test_docs_falls_back_to_repo_root(self, monkeypatch, tmp_path):
        monkeypatch.setattr(dp, "_BUNDLED_ROOT", tmp_path / "nonexistent")
        result = dp.resolve_data_dir("docs")
        assert result == dp._REPO_ROOT / "docs"

    def test_portfolios_falls_back_to_service_catalog(self, monkeypatch, tmp_path):
        monkeypatch.setattr(dp, "_BUNDLED_ROOT", tmp_path / "nonexistent")
        result = dp.resolve_data_dir("portfolios")
        assert result == dp._REPO_ROOT / "service-catalog" / "portfolios"


class TestBundledPreferred:
    def test_bundled_used_when_present(self, monkeypatch, tmp_path):
        # Create a fake bundled layout and point the resolver at it
        bundled = tmp_path / "researchstack_data"
        (bundled / "templates").mkdir(parents=True)
        (bundled / "docs").mkdir(parents=True)
        (bundled / "portfolios").mkdir(parents=True)
        monkeypatch.setattr(dp, "_BUNDLED_ROOT", bundled)

        assert dp.resolve_data_dir("templates") == bundled / "templates"
        assert dp.resolve_data_dir("docs") == bundled / "docs"
        assert dp.resolve_data_dir("portfolios") == bundled / "portfolios"

    def test_partial_bundle_falls_back_per_dir(self, monkeypatch, tmp_path):
        # Only templates bundled; docs should still fall back
        bundled = tmp_path / "researchstack_data"
        (bundled / "templates").mkdir(parents=True)
        monkeypatch.setattr(dp, "_BUNDLED_ROOT", bundled)

        assert dp.resolve_data_dir("templates") == bundled / "templates"
        assert dp.resolve_data_dir("docs") == dp._REPO_ROOT / "docs"


class TestRealRepoLayout:
    """With no bundle (the dev checkout), the real repo dirs must exist and resolve."""

    def test_templates_dir_exists(self):
        # In this repo, running from source, templates resolves to a real dir
        result = dp.resolve_data_dir("templates")
        assert result.exists()
        assert list(result.rglob("*.yaml"))  # has template files

    def test_docs_dir_exists(self):
        result = dp.resolve_data_dir("docs")
        assert result.exists()
        assert list(result.glob("*.md"))

"""Tests for core/docs_reader.py — markdown sectioning and keyword search."""

import pytest
from pathlib import Path

from core.docs_reader import DocsReader


@pytest.fixture
def reader():
    docs_dir = Path(__file__).parent.parent.parent / "docs"
    return DocsReader(docs_dir=docs_dir)


class TestSectioning:
    def test_sections_loaded(self, reader):
        assert reader.section_count > 0

    def test_lists_topics(self, reader):
        topics = reader.list_topics()
        assert len(topics) > 0
        # Known headings from the real docs
        assert any("Connecting" in t or "connect" in t.lower() for t in topics)

    def test_faq_questions_indexed_individually(self, reader):
        """FAQ **Question?** pairs should be searchable as their own sections."""
        topics = reader.list_topics()
        # A specific FAQ question should appear as its own topic
        assert any("connect to my EC2" in t for t in topics)


class TestSearch:
    def test_connect_query(self, reader):
        results = reader.search("how do I connect to my EC2 instance")
        assert len(results) > 0
        assert "EC2" in results[0]["heading"] or "connect" in results[0]["heading"].lower()

    def test_spot_query(self, reader):
        results = reader.search("spot instances savings")
        assert len(results) > 0
        assert any("spot" in r["heading"].lower() for r in results)

    def test_budget_query(self, reader):
        results = reader.search("budget alerts email")
        assert len(results) > 0
        assert any("budget" in r["heading"].lower() for r in results)

    def test_data_upload_query(self, reader):
        results = reader.search("upload large datasets to S3")
        assert len(results) > 0

    def test_no_match_returns_empty(self, reader):
        results = reader.search("quantum blockchain cryptocurrency mining")
        assert results == []

    def test_empty_query_returns_empty(self, reader):
        assert reader.search("") == []

    def test_stopword_only_query_returns_empty(self, reader):
        # Query of only stopwords produces no usable tokens
        assert reader.search("how do i the of") == []

    def test_max_results_respected(self, reader):
        results = reader.search("cost storage compute instance data", max_results=2)
        assert len(results) <= 2

    def test_results_have_required_fields(self, reader):
        results = reader.search("connect to instance")
        for r in results:
            assert "content" in r
            assert "source_file" in r
            assert "heading" in r
            assert r["content"]  # non-empty

    def test_heading_match_ranks_higher(self, reader):
        """A section whose heading matches should outrank body-only matches."""
        results = reader.search("Spot Instances")
        assert len(results) > 0
        # Top result should have 'spot' in the heading
        assert "spot" in results[0]["heading"].lower()


class TestSourceAttribution:
    def test_source_file_is_real(self, reader):
        results = reader.search("connect to EC2")
        for r in results:
            assert r["source_file"].endswith(".md")

    def test_faq_results_attributed_to_faq(self, reader):
        results = reader.search("how do I connect to my EC2 instance")
        # The top match should come from the FAQ
        assert results[0]["source_file"] == "faq.md"

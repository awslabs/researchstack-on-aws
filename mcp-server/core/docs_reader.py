"""Docs reader — reads and sections markdown docs for the get_guidance tool.

Not semantic search — keyword-overlap matching against sectioned markdown.
The docs corpus is small enough that this is sufficient and avoids the
complexity of a vector store.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path


# Common English words to ignore when matching keywords.
_STOPWORDS = {
    "a", "an", "the", "is", "are", "do", "does", "how", "what", "when", "where",
    "why", "can", "i", "my", "me", "to", "of", "in", "on", "for", "and", "or",
    "with", "about", "get", "should", "would", "this", "that", "it", "be", "as",
    "if", "from", "at", "by", "use", "using", "you", "your",
}


@dataclass
class DocSection:
    heading: str
    content: str
    source_file: str
    # Precomputed lowercase token set of heading + content for matching
    tokens: set[str] = field(default_factory=set)


class DocsReader:
    """Reads markdown docs, splits into sections, provides keyword search."""

    def __init__(self, docs_dir: Path | None = None):
        if docs_dir is None:
            from core.data_paths import resolve_data_dir
            docs_dir = resolve_data_dir("docs")
        self._docs_dir = docs_dir
        self._sections: list[DocSection] = []
        self._load_all()

    def _load_all(self) -> None:
        """Read all markdown files and split them into sections."""
        for md_file in sorted(self._docs_dir.glob("*.md")):
            self._parse_file(md_file)

    def _parse_file(self, path: Path) -> None:
        """Split a markdown file into sections by ## and ### headings.

        FAQ files use **Question?** bold lines as Q&A units within ## groups;
        we also index those individually so a question maps to its answer.
        """
        text = path.read_text()
        source = path.name

        # Split by ## or ### headings (keep the heading with its content)
        # Pattern matches a heading line and captures everything until the next heading.
        parts = re.split(r"\n(?=#{2,3}\s)", text)

        for part in parts:
            lines = part.strip().split("\n", 1)
            if not lines:
                continue
            first = lines[0].strip()
            if not first.startswith("#"):
                continue  # skip preamble before first heading

            heading = first.lstrip("#").strip()
            body = lines[1].strip() if len(lines) > 1 else ""
            content = part.strip()

            self._sections.append(self._make_section(heading, content, source))

            # For FAQ files, also index individual **Question?** Q&A pairs
            if source == "faq.md" and body:
                self._index_faq_qas(body, source)

    def _index_faq_qas(self, body: str, source: str) -> None:
        """Extract individual **Question?** ... answer pairs from FAQ body."""
        # Match a bold question line followed by its answer (until next bold Q or end)
        qa_pattern = re.compile(
            r"\*\*(.+?)\*\*\s*\n+(.*?)(?=\n\*\*|\Z)", re.DOTALL
        )
        for match in qa_pattern.finditer(body):
            question = match.group(1).strip()
            answer = match.group(2).strip()
            if question and answer:
                content = f"**{question}**\n\n{answer}"
                self._sections.append(self._make_section(question, content, source))

    def _make_section(self, heading: str, content: str, source: str) -> DocSection:
        tokens = self._tokenize(f"{heading} {content}")
        return DocSection(
            heading=heading,
            content=content,
            source_file=source,
            tokens=tokens,
        )

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        """Lowercase word tokens, minus stopwords and short tokens."""
        words = re.findall(r"[a-z0-9]+", text.lower())
        return {w for w in words if w not in _STOPWORDS and len(w) > 2}

    def search(self, topic: str, max_results: int = 3) -> list[dict]:
        """Return the sections that best match the topic keywords.

        Scores each section by keyword overlap with the query. Returns the
        top matches as dicts with content, source_file, and heading.
        """
        query_tokens = self._tokenize(topic)
        if not query_tokens:
            return []

        scored = []
        for section in self._sections:
            overlap = query_tokens & section.tokens
            if not overlap:
                continue
            # Score: overlap count, with a bonus for heading matches
            heading_tokens = self._tokenize(section.heading)
            heading_bonus = len(query_tokens & heading_tokens) * 2
            score = len(overlap) + heading_bonus
            scored.append((score, section))

        scored.sort(key=lambda x: x[0], reverse=True)

        return [
            {
                "content": section.content,
                "source_file": section.source_file,
                "heading": section.heading,
            }
            for _, section in scored[:max_results]
        ]

    def list_topics(self) -> list[str]:
        """Return all section headings (useful when no match is found)."""
        # Deduplicate while preserving order
        seen = set()
        topics = []
        for s in self._sections:
            key = (s.source_file, s.heading)
            if key not in seen:
                seen.add(key)
                topics.append(s.heading)
        return topics

    @property
    def section_count(self) -> int:
        return len(self._sections)


# --- Singleton ---

_docs_reader: DocsReader | None = None


def get_docs_reader() -> DocsReader:
    """Get the docs reader singleton."""
    global _docs_reader
    if _docs_reader is None:
        _docs_reader = DocsReader()
    return _docs_reader

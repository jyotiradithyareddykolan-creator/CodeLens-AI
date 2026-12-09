"""Pull Request Analyzer (Phase 5).

Read-only analysis of GitHub pull requests pinned to immutable base/head commits:
diff intelligence and deterministic checks (``changes``, ``diff``, ``symbols``,
``rules``, ``tests_map``, ``risk``), optional Gemini reviewers orchestrated with
LangGraph (``reviewers``, ``workflow``), validation and deduplication
(``validation``), and the analysis lifecycle (``lifecycle``, ``runner``).
"""

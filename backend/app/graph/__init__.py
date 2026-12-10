"""Dependency and call graph (Phase 6).

``extract`` finds call sites and heritage in parsed files, ``resolver`` resolves them
against the repository, ``build`` maintains the graph inside the indexing snapshot,
and ``queries`` / ``impact`` answer graph and change-impact questions.
"""

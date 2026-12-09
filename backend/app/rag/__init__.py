"""Repository-aware retrieval-augmented generation (Phase 4).

Pipeline: query analysis (``query``) -> hybrid retrieval (``retrieval``) -> context
assembly within a token budget (``context``) -> grounded answer generation and
citation validation (``generation``), orchestrated per chat message by ``chat``.
Each stage is independently testable; only ``generation`` talks to Gemini.
"""

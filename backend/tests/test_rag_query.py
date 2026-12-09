"""Deterministic query analysis (no LLM)."""

import pytest

from app.rag.query import analyze_query, split_identifier, stem


@pytest.mark.parametrize("question, intent, broad", [
    ("Where is user authentication implemented?", "definition", False),
    ("How does JWT verification work?", "broad", True),
    ("Which functions call create_user?", "usage", False),
    ("Explain the request flow from frontend to backend.", "broad", True),
    ("Where is the database connection configured?", "definition", False),
    ("What happens when a repository is indexed?", "general", False),
    ("Are there any circular dependencies?", "broad", True),
])
def test_intent_detection_on_example_questions(question, intent, broad):
    analysis = analyze_query(question)
    assert analysis.intent == intent
    assert analysis.needs_broad_context is broad


def test_identifiers_and_file_references_are_extracted():
    analysis = analyze_query("What does getUserName in app/services/auth_service.py return? See `IndexingPipeline.run()`")
    assert "getUserName" in analysis.identifiers
    assert "IndexingPipeline.run" in analysis.identifiers
    assert analysis.file_references == ["app/services/auth_service.py"]
    assert "run" in analysis.symbol_names() and "getUserName" in analysis.symbol_names()
    # File-name stems become keywords, stopwords do not.
    assert {"auth", "service"} <= set(analysis.keywords)
    assert "what" not in analysis.keywords and "does" not in analysis.keywords


def test_tsquery_uses_phrases_for_identifiers_and_prefixes_for_words():
    analysis = analyze_query("Which functions call create_user and getUserName when indexing?")
    query = analysis.tsquery()
    assert "(create <-> user)" in query
    assert "(getusername | (get <-> user <-> name))" in query
    assert "index:*" in query  # stemmed prefix match


def test_tsquery_cannot_be_injected():
    analysis = analyze_query("auth' | !& (:*) <-> drop table; -- `x'||y`")
    query = analysis.tsquery()
    assert query is not None
    # Only lower-case alphanumerics, our own operators and parentheses survive.
    assert set(query) <= set("abcdefghijklmnopqrstuvwxyz0123456789 |()<->:*")
    assert "'" not in query and ";" not in query and "!" not in query


def test_synonyms_expand_question_words_to_code_spellings():
    analysis = analyze_query("Where is the authentication configuration?")
    assert {"auth", "config", "settings"} <= set(analysis.keywords)


def test_empty_and_stopword_only_questions_have_no_keyword_query():
    assert analyze_query("what is this?").tsquery() is None


def test_follow_up_questions_reuse_the_previous_question():
    analysis = analyze_query("why does it fail?", previous_question="How does verify_token work?")
    assert analysis.is_follow_up
    assert "verify_token" in analysis.identifiers
    assert "verify_token" in analysis.retrieval_text
    standalone = analyze_query("Where is get_engine defined?", previous_question="How does verify_token work?")
    assert not standalone.is_follow_up and standalone.identifiers == ["get_engine"]


def test_helpers():
    assert split_identifier("HTTPServerError") == ["http", "server", "error"]
    assert split_identifier("verify_token") == ["verify", "token"]
    assert stem("indexed") == "index" and stem("settings") == "setting" and stem("auth") == "auth"

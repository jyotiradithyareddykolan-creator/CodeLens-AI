"""AI Codebase Chat API: conversations, grounded messages, ownership and isolation.

Gemini is mocked (embedding: deterministic hash vectors; generation: httpx
MockTransport). Retrieval, context assembly, validation and persistence are real.
"""

import uuid

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select

from app.api.v1.chat import get_chat_service
from app.core.config import settings
from app.core.rate_limit import chat_rate_limiter
from app.main import app
from app.models import Conversation, Message
from app.rag.chat import ChatService, title_from_question
from app.rag.generation import GeminiAnswerGenerator
from tests.rag_helpers import FakeEmbedder, GeminiStub, gemini_response, index_repository, make_repo

API_KEY = "test-gemini-key-0123456789"


@pytest.fixture(autouse=True)
def chat_env(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", API_KEY)
    chat_rate_limiter.reset()
    yield
    app.dependency_overrides.pop(get_chat_service, None)
    chat_rate_limiter.reset()


def use_gemini(*responses, embedder=None) -> GeminiStub:
    stub = GeminiStub(*responses)
    embedder = embedder or FakeEmbedder()

    async def no_sleep(_):
        return None

    app.dependency_overrides[get_chat_service] = lambda: ChatService(
        embedder_factory=lambda: embedder,
        generator_factory=lambda: GeminiAnswerGenerator(api_key=API_KEY, transport=stub.transport(), sleep=no_sleep),
    )
    return stub


def answer_citing(source_id="S1", **extra):
    return gemini_response({
        "answer": f"Tokens are verified by `verify_token`, which decodes the JWT [{source_id}].",
        "citations": [{"source_id": source_id, "note": "definition"}],
        "relationships": "", "evidence": "sufficient", **extra,
    })


async def indexed_repo(db_session, github_id=1, installation_id=10, repo_id=100):
    user, repo, headers = await make_repo(db_session, github_id, installation_id, repo_id, name=f"svc{repo_id}")
    await index_repository(db_session, repo)
    return user, repo, headers


async def new_conversation(client, repo, headers, **body):
    response = await client.post(f"/api/v1/repositories/{repo.id}/conversations", json=body or None, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ conversations

@pytest.mark.asyncio
async def test_conversation_crud(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    created = await new_conversation(client, repo, headers)
    assert created["title"] == "New Conversation" and created["message_count"] == 0
    named = await new_conversation(client, repo, headers, title="  Auth   questions ")
    assert named["title"] == "Auth questions"

    listing = (await client.get(f"/api/v1/repositories/{repo.id}/conversations", headers=headers)).json()
    assert {c["id"] for c in listing} == {created["id"], named["id"]}

    renamed = await client.patch(f"/api/v1/conversations/{created['id']}", json={"title": "Renamed"}, headers=headers)
    assert renamed.status_code == 200 and renamed.json()["title"] == "Renamed"
    assert (await client.patch(f"/api/v1/conversations/{created['id']}", json={"title": "   "},
                               headers=headers)).status_code == 422

    detail = (await client.get(f"/api/v1/conversations/{created['id']}", headers=headers)).json()
    assert detail["title"] == "Renamed" and detail["messages"] == [] and detail["repository_full_name"] == repo.full_name

    assert (await client.delete(f"/api/v1/conversations/{created['id']}", headers=headers)).status_code == 204
    assert (await client.get(f"/api/v1/conversations/{created['id']}", headers=headers)).status_code == 404
    listing = (await client.get(f"/api/v1/repositories/{repo.id}/conversations", headers=headers)).json()
    assert [c["id"] for c in listing] == [named["id"]]


@pytest.mark.asyncio
async def test_conversations_require_an_indexed_repository(client: AsyncClient, db_session):
    _, repo, headers = await make_repo(db_session)
    response = await client.post(f"/api/v1/repositories/{repo.id}/conversations", headers=headers)
    assert response.status_code == 409 and "not been indexed" in response.json()["detail"]


# ------------------------------------------------------------------ messages (full workflow)

@pytest.mark.asyncio
async def test_question_to_cited_answer_is_persisted(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    stub = use_gemini(answer_citing())
    conv = await new_conversation(client, repo, headers)

    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "How does verify_token check the JWT?"}, headers=headers)
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["user_message"]["role"] == "user" and data["user_message"]["content"].startswith("How does")
    answer = data["assistant_message"]
    assert answer["role"] == "assistant" and "[S1]" in answer["content"]
    assert answer["evidence"] == "sufficient" and answer["commit_sha"] == "f" * 40
    citation = answer["citations"][0]
    # The prompt's S1 is the best-ranked file; the citation carries its real location.
    prompt = stub.last_prompt()
    assert f'id="S1" path="{citation["file_path"]}" lines="{citation["chunk_start_line"]}-{citation["chunk_end_line"]}"' in prompt
    assert citation["file_path"] == "app/auth.py" and citation["symbol"] == "verify_token"
    assert "def verify_token" in citation["snippet"]
    assert answer["relevant_files"] == ["app/auth.py"]
    retrieval = answer["retrieval"]
    assert retrieval["retrieval"]["vector_status"] == "ok"
    assert retrieval["query"]["identifiers"] == ["verify_token"]
    assert retrieval["context"]["tokens_used"] <= retrieval["context"]["token_budget"]
    assert retrieval["generation"]["model"] == "gemini-3.5-flash-lite"
    assert data["conversation"]["title"] == "How does verify_token check the JWT?"
    assert data["conversation"]["message_count"] == 2

    # History is available afterwards, in order.
    messages = (await client.get(f"/api/v1/conversations/{conv['id']}/messages", headers=headers)).json()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["citations"][0]["chunk_id"] == citation["chunk_id"]


@pytest.mark.asyncio
async def test_follow_up_questions_send_history(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    embedder = FakeEmbedder()
    stub = use_gemini(answer_citing(), embedder=embedder)
    conv = await new_conversation(client, repo, headers)
    url = f"/api/v1/conversations/{conv['id']}/messages"
    await client.post(url, json={"content": "How does verify_token work?"}, headers=headers)
    second = await client.post(url, json={"content": "why would it fail?"}, headers=headers)
    assert second.status_code == 201
    contents = stub.requests[-1]["contents"]
    assert [c["role"] for c in contents] == ["user", "model", "user"]
    assert "How does verify_token work?" in contents[0]["parts"][0]["text"]
    # The follow-up is retrieved together with the previous question.
    assert "verify_token" in embedder.queries[-1]
    # Title is set from the first question only.
    assert second.json()["conversation"]["title"] == "How does verify_token work?"


@pytest.mark.asyncio
async def test_irrelevant_question_says_it_cannot_answer_without_calling_gemini(client: AsyncClient, db_session,
                                                                               monkeypatch):
    _, repo, headers = await indexed_repo(db_session)
    stub = use_gemini(answer_citing())
    monkeypatch.setattr(settings, "RAG_MIN_VECTOR_SIMILARITY", 0.99)
    conv = await new_conversation(client, repo, headers)
    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "How is the kubernetes helm chart deployed?"}, headers=headers)
    assert response.status_code == 201
    answer = response.json()["assistant_message"]
    assert answer["evidence"] == "insufficient" and answer["citations"] == []
    assert "can't answer it confidently" in answer["content"]
    assert stub.requests == []
    assert answer["retrieval"]["generation"] == {"skipped": "no_relevant_sources"}


@pytest.mark.asyncio
async def test_embedding_failure_falls_back_to_keyword_retrieval(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    use_gemini(answer_citing(), embedder=FakeEmbedder(fail=True))
    conv = await new_conversation(client, repo, headers)
    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "Where is verify_token?"}, headers=headers)
    assert response.status_code == 201
    answer = response.json()["assistant_message"]
    assert answer["retrieval"]["retrieval"]["vector_status"] == "unavailable"
    assert answer["citations"][0]["symbol"] == "verify_token"


@pytest.mark.asyncio
@pytest.mark.parametrize("gemini, status, fragment", [
    (httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED"}}), 429, "rate limited"),
    (httpx.Response(503), 503, "temporarily unavailable"),
    ({"candidates": [{"content": {"parts": [{"text": "not json"}]}, "finishReason": "STOP"}]}, 502, "invalid answer"),
    ({"promptFeedback": {"blockReason": "SAFETY"}}, 422, "declined"),
])
async def test_generation_failures_return_safe_errors_and_persist_nothing(client: AsyncClient, db_session,
                                                                         gemini, status, fragment):
    _, repo, headers = await indexed_repo(db_session)
    use_gemini(gemini)
    conv = await new_conversation(client, repo, headers)
    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "How does verify_token work?"}, headers=headers)
    assert response.status_code == status
    detail = response.json()["detail"]
    assert fragment in detail and API_KEY not in response.text and "Traceback" not in response.text
    count = (await db_session.execute(select(func.count()).select_from(Message))).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_conversation_deleted_while_answering_returns_404(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    stub = GeminiStub(answer_citing())
    conv = await new_conversation(client, repo, headers)

    class DeletingGenerator(GeminiAnswerGenerator):
        async def generate(self, *args, **kwargs):
            # Another tab deletes the conversation while the model is answering.
            await db_session.execute(delete(Conversation).where(Conversation.id == uuid.UUID(conv["id"])))
            await db_session.commit()
            return await super().generate(*args, **kwargs)

    async def no_sleep(_):
        return None

    app.dependency_overrides[get_chat_service] = lambda: ChatService(
        embedder_factory=FakeEmbedder,
        generator_factory=lambda: DeletingGenerator(api_key=API_KEY, transport=stub.transport(), sleep=no_sleep),
    )
    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "How does verify_token work?"}, headers=headers)
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Conversation not found"
    assert len(stub.requests) == 1
    count = (await db_session.execute(select(func.count()).select_from(Message))).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_missing_gemini_key_is_reported(client: AsyncClient, db_session, monkeypatch):
    _, repo, headers = await indexed_repo(db_session)
    use_gemini(answer_citing())
    conv = await new_conversation(client, repo, headers)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    response = await client.post(f"/api/v1/conversations/{conv['id']}/messages",
                                 json={"content": "How does verify_token work?"}, headers=headers)
    assert response.status_code == 503 and "GEMINI_API_KEY" in response.json()["detail"]


@pytest.mark.asyncio
async def test_message_validation(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    use_gemini(answer_citing())
    conv = await new_conversation(client, repo, headers)
    url = f"/api/v1/conversations/{conv['id']}/messages"
    for body in ({"content": "   "}, {"content": "x" * (settings.RAG_MAX_QUESTION_CHARS + 1)}, {},
                 {"content": "ok?", "path_prefix": "../etc"}, {"content": "ok?", "symbol_types": ["fn; drop"]}):
        assert (await client.post(url, json=body, headers=headers)).status_code == 422, body
    assert (await client.get("/api/v1/conversations/not-a-uuid", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_rate_limit(client: AsyncClient, db_session, monkeypatch):
    _, repo, headers = await indexed_repo(db_session)
    use_gemini(answer_citing())
    monkeypatch.setattr(chat_rate_limiter, "limit", 2)
    conv = await new_conversation(client, repo, headers)
    url = f"/api/v1/conversations/{conv['id']}/messages"
    for _ in range(2):
        assert (await client.post(url, json={"content": "verify_token?"}, headers=headers)).status_code == 201
    limited = await client.post(url, json={"content": "verify_token?"}, headers=headers)
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0


# ------------------------------------------------------------------ authorization and isolation

@pytest.mark.asyncio
async def test_endpoints_require_authentication(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    conv = await new_conversation(client, repo, headers)
    for method, path in [
        ("POST", f"/api/v1/repositories/{repo.id}/conversations"),
        ("GET", f"/api/v1/repositories/{repo.id}/conversations"),
        ("GET", f"/api/v1/repositories/{repo.id}/index/source?path=app/auth.py"),
        ("GET", f"/api/v1/conversations/{conv['id']}"),
        ("PATCH", f"/api/v1/conversations/{conv['id']}"),
        ("DELETE", f"/api/v1/conversations/{conv['id']}"),
        ("GET", f"/api/v1/conversations/{conv['id']}/messages"),
        ("POST", f"/api/v1/conversations/{conv['id']}/messages"),
    ]:
        assert (await client.request(method, path, json={"title": "x", "content": "x"})).status_code == 401, path


@pytest.mark.asyncio
async def test_other_users_cannot_see_or_use_conversations(client: AsyncClient, db_session):
    _, repo, owner = await indexed_repo(db_session, 1, 10, 100)
    _, _, intruder = await indexed_repo(db_session, 2, 20, 200)
    use_gemini(answer_citing())
    conv = await new_conversation(client, repo, owner)
    await client.post(f"/api/v1/conversations/{conv['id']}/messages", json={"content": "verify_token?"},
                      headers=owner)
    for method, path, body in [
        ("POST", f"/api/v1/repositories/{repo.id}/conversations", None),
        ("GET", f"/api/v1/repositories/{repo.id}/conversations", None),
        ("GET", f"/api/v1/repositories/{repo.id}/index/source?path=app/auth.py", None),
        ("GET", f"/api/v1/conversations/{conv['id']}", None),
        ("PATCH", f"/api/v1/conversations/{conv['id']}", {"title": "pwned"}),
        ("DELETE", f"/api/v1/conversations/{conv['id']}", None),
        ("GET", f"/api/v1/conversations/{conv['id']}/messages", None),
        ("POST", f"/api/v1/conversations/{conv['id']}/messages", {"content": "verify_token?"}),
    ]:
        response = await client.request(method, path, json=body, headers=intruder)
        assert response.status_code == 404, (method, path)
    # Nothing changed for the owner.
    detail = (await client.get(f"/api/v1/conversations/{conv['id']}", headers=owner)).json()
    assert detail["title"] != "pwned" and len(detail["messages"]) == 2


@pytest.mark.asyncio
async def test_conversation_lists_are_isolated_per_user_and_repository(client: AsyncClient, db_session):
    user, repo_a, headers = await indexed_repo(db_session, 1, 10, 100)
    from app.models import Repository

    inst_id = (await db_session.execute(select(Repository.installation_id).where(Repository.id == repo_a.id))).scalar_one()
    repo_b = Repository(installation_id=inst_id, github_repo_id=101, name="b", owner="org1", full_name="org1/b")
    db_session.add(repo_b)
    await db_session.commit()
    await index_repository(db_session, repo_b, files={"lib/b.py": "def only_in_b():\n    return 'b'\n"})

    conv_a = await new_conversation(client, repo_a, headers)
    conv_b = await new_conversation(client, repo_b, headers)
    list_a = (await client.get(f"/api/v1/repositories/{repo_a.id}/conversations", headers=headers)).json()
    list_b = (await client.get(f"/api/v1/repositories/{repo_b.id}/conversations", headers=headers)).json()
    assert [c["id"] for c in list_a] == [conv_a["id"]] and [c["id"] for c in list_b] == [conv_b["id"]]

    # Retrieval for a conversation only sees its own repository's code.
    stub = use_gemini(answer_citing())
    response = await client.post(f"/api/v1/conversations/{conv_b['id']}/messages",
                                 json={"content": "Compare verify_token and only_in_b"}, headers=headers)
    assert response.status_code == 201
    prompt = stub.last_prompt()
    assert 'path="lib/b.py"' in prompt and "app/auth.py" not in prompt and "verify_token(token" not in prompt
    assert response.json()["assistant_message"]["citations"]
    for citation in response.json()["assistant_message"]["citations"]:
        assert citation["file_path"] == "lib/b.py"


@pytest.mark.asyncio
async def test_disconnected_repository_hides_its_conversations(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    conv = await new_conversation(client, repo, headers)
    assert (await client.delete(f"/api/v1/repositories/{repo.id}", headers=headers)).status_code == 200
    assert (await client.get(f"/api/v1/conversations/{conv['id']}", headers=headers)).status_code == 404


# ------------------------------------------------------------------ cited source viewer

@pytest.mark.asyncio
async def test_indexed_source_rebuilds_the_file_with_real_line_numbers(client: AsyncClient, db_session):
    _, repo, headers = await indexed_repo(db_session)
    from tests.rag_helpers import FILES

    response = await client.get(f"/api/v1/repositories/{repo.id}/index/source",
                                params={"path": "app/auth.py"}, headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["content"].split("\n") == FILES["app/auth.py"].rstrip("\n").split("\n")
    verify = next(c for c in data["chunks"] if c["symbol"] == "verify_token")
    lines = data["content"].split("\n")
    assert lines[verify["start_line"] - 1].startswith("def verify_token")
    assert data["commit_sha"] == "f" * 40
    missing = await client.get(f"/api/v1/repositories/{repo.id}/index/source", params={"path": "nope.py"},
                               headers=headers)
    assert missing.status_code == 404 and "not in the current index" in missing.json()["detail"]


def test_title_from_question():
    assert title_from_question("  How   does auth work? ") == "How does auth work?"
    long = title_from_question("word " * 40)
    assert len(long) <= 81 and long.endswith("…")


@pytest.mark.asyncio
async def test_search_modes(client: AsyncClient, db_session, monkeypatch):
    _, repo, headers = await indexed_repo(db_session)
    url = f"/api/v1/repositories/{repo.id}/search"
    keyword = await client.get(url, params={"q": "create_user", "mode": "keyword"}, headers=headers)
    assert keyword.status_code == 200 and keyword.json()["mode"] == "keyword"
    assert any(r["chunk"]["symbol_name"] == "create_user" for r in keyword.json()["results"])

    from app.api.v1 import indexing as indexing_api

    monkeypatch.setattr(indexing_api, "GeminiEmbedder", lambda: FakeEmbedder())
    hybrid = await client.get(url, params={"q": "verify_token JWT", "mode": "hybrid"}, headers=headers)
    body = hybrid.json()
    assert hybrid.status_code == 200 and body["retrieval"]["vector_status"] == "ok"
    assert body["results"][0]["chunk"]["symbol_name"] == "verify_token"
    assert set(body["results"][0]["signal_ranks"]) >= {"vector", "keyword"}
    assert (await client.get(url, params={"q": "x y", "mode": "bogus"}, headers=headers)).status_code == 422

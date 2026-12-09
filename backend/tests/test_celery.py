from app.workers.celery_app import (
    ANALYZE_PULL_REQUEST_TASK_NAME,
    INDEX_REPOSITORY_TASK_NAME,
    INCREMENTAL_REINDEX_TASK_NAME,
    celery_app,
    missing_application_tasks,
    ping_task,
)


def test_celery_task_registration():
    """Verify Celery tasks are properly discovered and registered."""
    registered_tasks = celery_app.tasks.keys()
    assert "app.workers.tasks.ping" in registered_tasks


def test_missing_phase_tasks_are_explicitly_reported():
    # Indexing tasks are implemented (Phase 3); PR analysis is implemented (Phase 5).
    assert missing_application_tasks() == frozenset()
    assert ANALYZE_PULL_REQUEST_TASK_NAME not in missing_application_tasks()
    assert INDEX_REPOSITORY_TASK_NAME not in missing_application_tasks()
    assert INCREMENTAL_REINDEX_TASK_NAME not in missing_application_tasks()


def test_ping_task_execution():
    """Test ping task returns pong directly."""
    result = ping_task.apply().get()
    assert result == "pong"


def test_analyze_pull_request_task_contract(monkeypatch):
    """The PR task is late-acked, bounded, routed to its queue, and turns "retry" into a Celery retry."""
    import pytest
    from celery.exceptions import Retry

    from app.pr_analysis import runner
    from app.workers import tasks

    task = celery_app.tasks[ANALYZE_PULL_REQUEST_TASK_NAME]
    assert task.acks_late is True and task.soft_time_limit and task.time_limit > task.soft_time_limit

    async def finished(analysis_id):
        return runner.RunOutcome("completed", "done")

    monkeypatch.setattr(runner, "run_pr_analysis", finished)
    result = tasks.analyze_pull_request.apply(args=["abc"]).get()
    assert result == {"analysis_id": "abc", "status": "completed", "message": "done"}

    async def later(analysis_id):
        return runner.RunOutcome("retry", "rate limited", retry_after=42)

    monkeypatch.setattr(runner, "run_pr_analysis", later)
    retried = []
    monkeypatch.setattr(tasks.analyze_pull_request, "retry",
                        lambda countdown=None, **kw: retried.append(countdown) or Retry())
    with pytest.raises(Retry):
        tasks.analyze_pull_request.run("abc")
    assert retried == [42]

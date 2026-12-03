"""M6: failed jobs and dead audits email the team (OPS_ALERT_EMAIL)."""

import pytest

from core import ops_alerts
from core.settings import Settings
from worker import main


class FakeRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.keys:
            return False
        self.keys.add(key)
        return True


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def fake_alert(settings: Settings, subject: str, text: str) -> int:
        sent.append((subject, text))
        return 1

    monkeypatch.setattr(main, "send_ops_alert", fake_alert)
    return sent


async def broken_job(ctx: dict, audit_id: str) -> None:
    raise RuntimeError(f"crawl of {audit_id} broke")


async def test_alert_only_on_the_last_try(alerts) -> None:
    job = main.alert_on_failure(broken_job, max_tries=3)
    redis = FakeRedis()
    for attempt in (1, 2):
        with pytest.raises(RuntimeError):
            await job({"job_try": attempt, "redis": redis, "job_id": "audit:1"}, "a1")
    assert alerts == []
    with pytest.raises(RuntimeError):  # still raised, so Arq records the failure
        await job({"job_try": 3, "redis": redis, "job_id": "audit:1"}, "a1")
    assert len(alerts) == 1
    subject, text = alerts[0]
    assert subject == "Job broken_job failed"
    assert "try 3" in text and "RuntimeError: crawl of a1 broke" in text and "audit:1" in text


async def test_one_alert_an_hour_per_job(alerts) -> None:
    job = main.alert_on_failure(broken_job)
    ctx = {"job_try": 1, "redis": FakeRedis()}
    for _ in range(3):
        with pytest.raises(RuntimeError):
            await job(ctx, "a1")
    assert len(alerts) == 1


async def test_a_failing_alert_does_not_hide_the_job_error(monkeypatch) -> None:
    async def broken_alert(*args: object) -> int:
        raise ConnectionError("mail down")

    monkeypatch.setattr(main, "send_ops_alert", broken_alert)
    with pytest.raises(RuntimeError, match="broke"):
        await main.alert_on_failure(broken_job)({"job_try": 1}, "a1")


async def test_successful_jobs_send_nothing(alerts) -> None:
    async def fine(ctx: dict) -> str:
        return "done"

    assert await main.alert_on_failure(fine)({"job_try": 1}) == "done"
    assert alerts == []


def test_jobs_keep_their_names() -> None:
    names = {f.name for f in main.WorkerSettings.functions if hasattr(f, "name")}
    assert {"run_site_audit", "collect_rank_results", "sweep_stale_audits"} <= names
    audit = next(
        f for f in main.WorkerSettings.functions if getattr(f, "name", "") == "run_site_audit"
    )
    assert audit.max_tries == main.AUDIT_TRIES
    cron_names = {c.name for c in main.WorkerSettings.cron_jobs}
    assert "cron:daily_rank_schedule" in cron_names


async def test_dead_audits_alert(alerts, monkeypatch) -> None:
    async def two_failed(sessionmaker: object) -> int:
        return 2

    monkeypatch.setattr(main.audit_job, "sweep_stale_audits", two_failed)
    assert await main.sweep_stale_audits({"sessionmaker": object()}) == 2
    assert alerts and alerts[0][0] == "Site audits stopped" and "2 site audit" in alerts[0][1]

    async def none_failed(sessionmaker: object) -> int:
        return 0

    alerts.clear()
    monkeypatch.setattr(main.audit_job, "sweep_stale_audits", none_failed)
    assert await main.sweep_stale_audits({"sessionmaker": object()}) == 0
    assert alerts == []


async def test_ops_alert_goes_to_every_address(monkeypatch) -> None:
    sent: list = []

    async def fake_send(message, settings=None, client=None) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr(ops_alerts, "send_email", fake_send)
    settings = Settings(ops_alert_email="a@example.com, b@example.com")
    assert await ops_alerts.send_ops_alert(settings, "Job x failed", "Error: <bad>\n\nmore") == 2
    assert [m.to for m in sent] == ["a@example.com", "b@example.com"]
    assert sent[0].subject == "[Dhrona SEO] Job x failed"
    assert "&lt;bad&gt;" in sent[0].html and "<bad>" in sent[0].text
    assert await ops_alerts.send_ops_alert(Settings(ops_alert_email=""), "s", "t") == 0

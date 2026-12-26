"""Pages must not run one query per row: that is invisible with demo data and slow with real data."""
from app.domain.privileges import Preset
from app.repositories.base import Repository


def test_the_plan_list_reads_every_rate_table_in_one_query(env, monkeypatch):
    env.seed()
    root = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    ran: list[str] = []
    run = Repository._all
    monkeypatch.setattr(Repository, "_all", lambda self, sql, params=None: (ran.append(sql), run(self, sql, params))[1])
    plans = env.client.get("/api/underwriting/plans", headers=root).json()
    assert len(plans) > 10 and all(p["rates"] for p in plans if p["is_active"])
    assert sum("plan_rates" in sql for sql in ran) == 1

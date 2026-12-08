from __future__ import annotations

from decimal import Decimal

from app.domain.pricing import Rate, check_rate_table, strategy_for
from tests import factories as f


def test_seeding_loads_the_prototype_catalogue(env):
    added = env.seed()
    assert added == {"providers": 2, "products": 7, "plans": 36}        # 1 motor + 23 handset + 3 travel + 6 health + 3 term life
    assert f.one(env.conn, "SELECT count(*) FROM plans pl JOIN products pr ON pr.id=pl.product_id WHERE pr.code='bike'") == 0   # no real rates yet
    assert f.one(env.conn, "SELECT count(*) FROM plan_rates r JOIN plans p ON p.id=r.plan_id JOIN products pr ON pr.id=p.product_id WHERE pr.code='travel'") == 72


def test_seeding_twice_adds_nothing_and_never_overwrites_underwriting_changes(env):
    env.seed()
    f.run(env.conn, "UPDATE plan_rates SET amount=2.0 WHERE plan_id=%s AND (criteria->>'tracker')='true'", (env.plan_id("motor", "comprehensive"),))
    assert env.seed() == {"providers": 0, "products": 0, "plans": 0}
    assert f.one(env.conn, "SELECT amount FROM plan_rates WHERE plan_id=%s AND (criteria->>'tracker')='true'", (env.plan_id("motor", "comprehensive"),)) == Decimal("2.0000")


def test_every_seeded_rate_table_passes_the_same_validation_underwriters_face(env):
    env.seed()
    with env.conn.cursor() as cur:
        cur.execute("SELECT pl.id, pr.pricing_strategy, pl.terms FROM plans pl JOIN products pr ON pr.id=pl.product_id")
        plans = cur.fetchall()
    assert len(plans) == 36
    for plan_id, strategy, terms in plans:
        with env.conn.cursor() as cur:
            cur.execute("SELECT method, criteria, amount FROM plan_rates WHERE plan_id=%s", (plan_id,))
            rates = [Rate(m, dict(c), Decimal(a)) for m, c, a in cur.fetchall()]
        assert rates
        check_rate_table(strategy_for(strategy), rates, terms)


def test_seeded_prices_match_the_prototype(env):
    env.seed()

    def amount(product, plan, **criteria):
        import json
        return f.one(env.conn, "SELECT r.amount FROM plan_rates r WHERE r.plan_id=%s AND r.criteria=%s::jsonb", (env.plan_id(product, plan), json.dumps(criteria)))
    assert amount("travel", "majestic", trip="single", traveller="individual", duration_days=14) == Decimal("5550")
    assert amount("travel", "majestic-plus", trip="single", traveller="individual", duration_days=14) == Decimal("6450")   # derived: round(5550*4250/3650/50)*50
    assert amount("travel", "no-icing", trip="single", traveller="family", duration_days=30) == Decimal("5750")
    assert amount("travel", "majestic", trip="annual", traveller="individual", duration_days=365) == Decimal("20250")
    assert amount("health-takaful", "silver", age_min=18, age_max=44) == Decimal("14170")
    assert amount("health-conventional", "gold", age_min=2, age_max=17) == Decimal("22750")
    assert f.one(env.conn, "SELECT r.amount FROM plan_rates r WHERE r.plan_id=%s", (env.plan_id("term-life", "cover-500k"),)) == Decimal("240")
    assert f.one(env.conn, "SELECT r.amount FROM plan_rates r WHERE r.plan_id=%s", (env.plan_id("handset", "gold"),)) == Decimal("138")


def test_the_seed_command_refuses_to_run_without_acknowledging_the_rates_are_illustrative(monkeypatch, capsys):
    import sys

    from app import seed
    monkeypatch.setattr(sys, "argv", ["seed"])
    assert seed.main() == 2 and "ILLUSTRATIVE" in capsys.readouterr().out

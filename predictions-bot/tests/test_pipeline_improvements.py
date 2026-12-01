"""Tests for the six targeted pipeline improvements."""
from __future__ import annotations

import math
from datetime import timedelta

import pytest

from predbot.config import Config
from predbot.model.ensemble import Scored
from predbot.providers.base import Event, MarketLine
from tests.pipeline_helpers import select

from tests.conftest import dt


# ── helpers (same pattern as test_picker.py) ────────────────────────────────

def ev(i, sport="football", league=None, home=None, away=None):
    # One real-world match per index: a distinct day per kickoff keeps the
    # picker's fuzzy same-fixture linker (same sport + kickoff within 3h +
    # similar names) from treating two different synthetic events - e.g.
    # "Home10" and "Home11", similar enough on their own - as one match.
    return Event(provider="test", provider_event_id=str(i), sport=sport,
                 league=league or f"L{i}", home=home or f"Home{i}",
                 away=away or f"Away{i}", start=dt(hh=20) + timedelta(days=i), sources=["a", "b"])


def sc(event, market="result3", selection="home", p_model=0.72, price=1.55, *,
       line=None, n_books=3, period="full", agreement=1.0, ev_val=0.05):
    ml = MarketLine(market, selection, price, line=line, n_books=n_books,
                    period=period, stat="points", entity="all")
    return Scored(event=event, line=ml, p_market=p_model - 0.02,
                  p_model=p_model, sources={"market": p_model, "elo": p_model},
                  agreement=agreement, ev=ev_val, edge=0.01,
                  label=f"{market}:{selection}", liquidity=1.0)


def cfg(**overrides) -> Config:
    c = Config()
    for k, v in overrides.items():
        object.__setattr__(c, k, v)
    return c


# ── Fix 2: period cap ────────────────────────────────────────────────────────





# ── Fix 3: top min books ─────────────────────────────────────────────────────

def test_top_single_book_leg_excluded():
    """A leg with n_books=1 must not enter the Top ticket when TOP_MIN_BOOKS=2."""
    now = dt()
    # One event with only 1 book — high enough probability to otherwise qualify
    lone = sc(ev(0), p_model=0.75, price=1.45, n_books=1, agreement=0.9)
    # Pad daily pool
    daily_pad = [sc(ev(i), p_model=0.72, price=1.35, n_books=4) for i in range(1, 20)]
    c = cfg(top_min_prob=0.62, top_min_books=2)
    ps = select([lone] + daily_pad, c, now)
    assert all(s.line.n_books >= 2 for s in ps.top), (
        f"Top pick with n_books < 2 slipped through: {[(s.label, s.line.n_books) for s in ps.top]}"
    )


def test_top_min_books_config_field_exists():
    c = Config()
    assert hasattr(c, "top_min_books")
    assert c.top_min_books >= 1


# ── Fix 4: daily_min_prob respected ──────────────────────────────────────────

def test_daily_min_prob_gate_respected():
    """Picks below daily_min_prob must not appear in the daily list."""
    now = dt()
    # Raises the bar to 0.70
    c = cfg(daily_min_prob=0.70)
    below = [sc(ev(i), p_model=0.65, price=1.60) for i in range(20)]
    above = [sc(ev(j), p_model=0.75, price=1.35, n_books=4) for j in range(20, 40)]
    ps = select(below + above, c, now)
    for pick in ps.daily:
        assert pick.p_model >= 0.70, (
            f"Daily pick with p_model={pick.p_model:.3f} below daily_min_prob=0.70"
        )


# ── Fix 5: baseball period scale ─────────────────────────────────────────────

def test_baseball_period_scale_1h_is_full():
    """For baseball a '1h' period should use scale 1.0, not 0.44."""
    from predbot.model.poisson import _period_scale
    assert _period_scale("1h", "baseball") == 1.0, (
        "Baseball '1h' should scale to 1.0 (no halves in baseball)"
    )


def test_football_period_scale_1h_unchanged():
    """Football '1h' must still use 0.44."""
    from predbot.model.poisson import _period_scale
    assert _period_scale("1h", "football") == 0.44


def test_period_scale_function_exported():
    """_period_scale must be importable from predbot.model.poisson."""
    from predbot.model.poisson import _period_scale  # noqa: F401


# ── Fix 6: Elo harvest helper is importable and callable ─────────────────────

def test_elo_harvest_function_exists():
    """_harvest_elo_from_espn must exist and return 0 when no ESPN provider is present."""
    from predbot.jobs.settle import _harvest_elo_from_espn
    from predbot.storage.db import Database
    from predbot.model.elo import Elo

    # Minimal stub resolver with no ESPN provider
    class FakeResolver:
        providers = {}

    db = Database(":memory:")
    elo = Elo(db)
    result = _harvest_elo_from_espn(FakeResolver(), db, elo)
    assert result == 0


# ── Fix 1: .gitignore replay exception ───────────────────────────────────────

def test_gitignore_has_replay_db_exception():
    """.gitignore must have the replay.db exception so the file can be committed."""
    import os
    gitignore_path = os.path.join(os.path.dirname(__file__), "..", ".gitignore")
    with open(gitignore_path) as f:
        content = f.read()
    assert "!tests/fixtures/replay/replay.db" in content, (
        ".gitignore is still blocking tests/fixtures/replay/replay.db"
    )


def _top_row(i, price, prob, books, sport="basketball"):
    return {"id": f"r{i}", "fixture_key": f"f{i}", "canonical_event_id": f"e{i}", "status": "pending",
            "start_utc": "2026-12-01T20:00:00Z", "sport": sport, "market": "result2", "selection": "home",
            "period": "full", "stat": "points", "entity": "all", "line": None, "price": price, "prob": prob,
            "ev": -0.02, "edge_ev": None, "rank_score": prob - 0.04, "books": books, "quality": "main",
            "league": "L", "sources": {}}


def test_top_falls_back_to_two_books_only_when_the_strict_pool_cannot_make_a_ticket():
    """1 Dec 2026: the only 3-book leg paid 1.22 so no Bet of the Day was published; two 2-book legs made 2.13."""
    from predbot.selection.top import select_top
    rows = [_top_row(0, 1.2198, 0.80, 7), _top_row(1, 1.4745, 0.65, 2), _top_row(2, 1.446, 0.68, 2)]
    cfg = Config()
    assert cfg.top_min_books == 3 and cfg.top_min_books_fallback == 2
    top, diag = select_top(rows, cfg, "2026-12-01T08:20:00Z")
    assert 2.0 <= diag["combined_odds"] <= 2.5 and len(top) == 2 and diag["min_books_used"] == 2


def test_top_keeps_the_strict_three_book_pool_whenever_it_succeeds():
    from predbot.selection.top import select_top
    rows = [_top_row(0, 1.40, 0.72, 4), _top_row(1, 1.45, 0.70, 4), _top_row(2, 1.43, 0.71, 2)]
    top, diag = select_top(rows, Config(), "2026-12-01T08:20:00Z")
    assert top and "min_books_used" not in diag and all(r["books"] >= 3 for r in top)


def test_top_never_falls_back_below_the_configured_floor_and_can_be_disabled():
    import dataclasses
    from predbot.selection.top import select_top
    one_book = [_top_row(0, 1.45, 0.70, 1), _top_row(1, 1.45, 0.70, 1)]
    assert select_top(one_book, Config(), "2026-12-01T08:20:00Z")[0] == []
    two_book = [_top_row(0, 1.45, 0.70, 2), _top_row(1, 1.45, 0.70, 2)]
    off = dataclasses.replace(Config(), top_min_books_fallback=3)
    assert select_top(two_book, off, "2026-12-01T08:20:00Z")[0] == []

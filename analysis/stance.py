"""Stance: do southpaws win more often than orthodox fighters?

The question is answered with the bouts that pit a southpaw against an orthodox fighter, and only those:
  * orthodox vs orthodox (and southpaw vs southpaw) says nothing about stance: one side wins, the other loses,
    and both have the same stance;
  * each such bout, if it is decided, is one trial: "did the southpaw win?". With no stance effect that is a
    coin flip, so under the null hypothesis the number of southpaw wins is Binomial(n, 0.5);
  * the test is the **exact one-sided binomial test**: H0: p = 0.5, H1: p > 0.5 ("southpaws have an
    advantage"). The p-value is P(X >= southpaw wins) for X ~ Binomial(n, 0.5), computed exactly (no normal
    approximation, so it stays right for small n). The two-sided p-value (any difference) is shown too, with a
    Wilson 95% confidence interval for the southpaw win rate.
Draws are left out (neither side won). The "every appearance" table is kept as a description, not tested: its
two rows aren't independent samples (every bout puts one fighter in each corner, so the same bouts fill both).

Two things the test can't fix, shown underneath so the verdict is read with care:
  * power: how many mixed bouts it takes to reliably detect a small edge (55% or 60%);
  * confounding: if the southpaws in those bouts were simply better fighters (higher attribute totals on their
    pre-fight sheets), a southpaw win rate above 50% would be about ability, not stance.
Also: the same fighter can appear in several bouts, so the trials aren't fully independent.

Pure Python (math, statistics): no scipy needed.
"""

from __future__ import annotations
from math import comb, sqrt
from statistics import NormalDist, mean

import sqlite3

from analysis import formatter
from analysis.common import completed_bouts, pct, prefight_sides, side
from analysis.results import _win_rate_by
from api.PrizeFighterAPI import STANCES

ALPHA = 0.05                   # significance level for the verdict
SMALL_EDGES = (0.55, 0.60)     # true southpaw win rates to size the sample for
POWER = 0.80
ATTRIBUTES = ("strength", "speed", "stamina", "endurance", "chin", "jab", "cross", "lead_hook", "rear_hook",
              "lead_uppercut", "rear_uppercut")


def run(conn: sqlite3.Connection) -> None:
    formatter.title("Stance")
    bouts = completed_bouts(conn)
    if not bouts:
        formatter.note("No results recorded yet.")
        return

    formatter.subtitle("Win rate by stance (every appearance; description only)")
    _win_rate_by(bouts, "stance", list(STANCES))

    mixed = mixed_bouts(bouts)
    decided = [b for b in mixed if b["winner"] is not None]
    southpaw_wins = sum(southpaw_won(b) for b in decided)
    formatter.subtitle("Orthodox vs southpaw bouts")
    formatter.note(f"Bouts between an orthodox and a southpaw fighter: {len(mixed)} "
                   f"({len(mixed) - len(decided)} draw(s) left out)")
    if not decided:
        formatter.note("None decided yet: nothing to test.")
        return
    formatter.note(f"Southpaw won {southpaw_wins} of {len(decided)} ({pct(southpaw_wins, len(decided))})")

    formatter.subtitle("Hypothesis test: exact binomial, H0 p = 0.5 vs H1 p > 0.5")
    test = binomial_test(southpaw_wins, len(decided))
    low, high = wilson_interval(southpaw_wins, len(decided))
    formatter.table(["", "value"], [
        ["trials (decided mixed bouts)", len(decided)],
        ["southpaw wins", southpaw_wins],
        ["southpaw win rate", f"{100 * southpaw_wins / len(decided):.1f}%"],
        ["95% confidence interval (Wilson)", f"{100 * low:.1f}% to {100 * high:.1f}%"],
        ["p-value, one-sided (p > 0.5)", f"{test['greater']:.4f}"],
        ["p-value, two-sided (p != 0.5)", f"{test['two_sided']:.4f}"],
    ])
    formatter.line()
    formatter.note(verdict(test["greater"], southpaw_wins, len(decided)))

    formatter.subtitle(f"Sample size: mixed bouts needed to detect an edge ({POWER:.0%} power, one-sided, alpha {ALPHA})")
    formatter.table(["true southpaw win rate", "decided mixed bouts needed", "you have"],
                    [[f"{100 * p:.0f}%", bouts_needed(p), len(decided)] for p in SMALL_EDGES])

    _ability_check(conn, decided)


def mixed_bouts(bouts: list[dict]) -> list[dict]:
    """Bouts with one orthodox and one southpaw fighter."""
    return [b for b in bouts if {b["red_stance"], b["blue_stance"]} == {"Orthodox", "Southpaw"}]


def southpaw_won(bout: dict) -> bool:
    return bout[f"{side(bout, bout['winner'])}_stance"] == "Southpaw"


def binomial_test(successes: int, trials: int, p: float = 0.5) -> dict:
    """Exact binomial test of H0: rate = p. 'greater': P(X >= successes); 'less': P(X <= successes); 'two_sided':
    the total probability of outcomes no more likely than the one seen (the usual exact two-sided test)."""
    probs = [comb(trials, k) * p ** k * (1 - p) ** (trials - k) for k in range(trials + 1)]
    seen = probs[successes]
    return {
        "greater": min(1.0, sum(probs[successes:])),
        "less": min(1.0, sum(probs[:successes + 1])),
        "two_sided": min(1.0, sum(q for q in probs if q <= seen * (1 + 1e-7))),
    }


def wilson_interval(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a proportion (behaves well near 0, 1 and for small n)."""
    if trials == 0:
        return 0.0, 1.0
    z = NormalDist().inv_cdf(1 - (1 - confidence) / 2)
    rate = successes / trials
    centre = (rate + z * z / (2 * trials)) / (1 + z * z / trials)
    half = z * sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials)) / (1 + z * z / trials)
    return max(0.0, centre - half), min(1.0, centre + half)


def bouts_needed(true_rate: float, alpha: float = ALPHA, power: float = POWER) -> int:
    """Decided mixed bouts needed for a one-sided test at `alpha` to detect `true_rate` (vs 0.5) with `power`
    (normal approximation)."""
    z_alpha, z_power = NormalDist().inv_cdf(1 - alpha), NormalDist().inv_cdf(power)
    n = ((z_alpha * 0.5 + z_power * sqrt(true_rate * (1 - true_rate))) / (true_rate - 0.5)) ** 2
    return int(n) + (n % 1 > 0)


def verdict(p_value: float, wins: int, trials: int) -> str:
    rate = wins / trials
    if p_value < ALPHA:
        return (f"p = {p_value:.4f} < {ALPHA}: reject H0. Southpaws won more than half of these bouts by more than "
                f"chance alone would explain (subject to the ability check below).")
    if rate <= 0.5:
        return (f"p = {p_value:.4f}: no evidence of a southpaw advantage; southpaws won {100 * rate:.1f}% of these "
                f"bouts, not more than half.")
    return (f"p = {p_value:.4f} >= {ALPHA}: can't reject H0. Southpaws won {100 * rate:.1f}%, but with {trials} "
            f"bouts that is within what a coin flip produces. Not proof of no edge: see the sample size below.")


def _ability_check(conn: sqlite3.Connection, decided: list[dict]) -> None:
    """Were the southpaws in these bouts the stronger fighters? Compares attribute totals on pre-fight sheets."""
    sheets = prefight_sides(conn)
    gaps, southpaw_stronger, stronger_won = [], 0, 0
    for b in decided:
        south = b["red"] if b["red_stance"] == "Southpaw" else b["blue"]
        orth = b["blue"] if south == b["red"] else b["red"]
        s, o = sheets.get((b["bout_id"], south)), sheets.get((b["bout_id"], orth))
        if s is None or o is None:
            continue
        gap = sum(s[a] for a in ATTRIBUTES) - sum(o[a] for a in ATTRIBUTES)
        gaps.append(gap)
        southpaw_stronger += gap > 0
        stronger_won += (gap > 0 and b["winner"] == south) or (gap < 0 and b["winner"] == orth)
    formatter.subtitle("Ability check (mixed bouts with both pre-fight sheets)")
    if not gaps:
        formatter.note("No mixed bout has both pre-fight sheets yet: ability can't be compared.")
        return
    even = sum(g == 0 for g in gaps)
    formatter.table(["", "value"], [
        ["bouts with both sheets", len(gaps)],
        ["average attribute total, southpaw minus orthodox", f"{mean(gaps):+.1f}"],
        ["southpaw had the higher attribute total", f"{southpaw_stronger} ({pct(southpaw_stronger, len(gaps))})"],
        ["higher attribute total won (ties left out)", f"{stronger_won} of {len(gaps) - even}"],
    ])
    formatter.line()
    formatter.note("If southpaws were usually the stronger fighter, their win rate says more about ability than "
                   "stance. A fairer test then compares like with like, e.g. a logistic regression of the win on "
                   "stance and the attribute gap together.")

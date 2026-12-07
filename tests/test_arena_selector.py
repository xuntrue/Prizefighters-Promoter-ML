from __future__ import annotations
from pathlib import Path

import argparse
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` can be imported from anywhere

from api.PrizeFighterAPI import CareerStatistics                      # noqa: E402
from tests.helpers import STANDARD_ARENAS, World, describe, ids, why  # noqa: E402

VERBOSE = True


def show(result: dict) -> None:
    if VERBOSE:
        print(describe(result))


# --------------------------------------------------------------------------- #
# A fighter's home country has no arenas
# --------------------------------------------------------------------------- #
def test_ghana_red_corner_has_no_arena_in_the_database():
    """Red from Ghana (no Ghanaian arenas listed), blue from the UK, 20,000 fans."""
    w = World()
    try:
        main = w.bout("GH", "GB", red_fans=6000, blue_fans=14000)
        r = w.options(main); show(r)
        assert r["mode"] == "sellout" and r["total_fans"] == 20000
        assert ids(r) == [1, 4, 2, 7, 12], ids(r)                          # still a full list of 5, closest fit first
        assert not any(a["country"] == "GH" for a in r["options"])        # nothing invented for Ghana
        assert why(r, 4) == ["Blue corner's country"] and why(r, 1) == ["United States"]
        assert all("Red corner's country" not in a["why"] for a in r["options"])   # the red slot is simply skipped
    finally:
        w.close()


def test_ghana_with_an_arena_for_contrast():
    """Same bout, but now there IS an arena in Ghana (15,000 seats): it takes the red-corner slot."""
    arenas = STANDARD_ARENAS + [(13, "Accra Sports", "GH", "Accra", 15000)]
    w = World(arenas=arenas)
    try:
        main = w.bout("GH", "GB", red_fans=6000, blue_fans=14000)
        r = w.options(main); show(r)
        assert ids(r) == [1, 4, 2, 13, 7], ids(r)
        assert why(r, 13) == ["Red corner's country"]
    finally:
        w.close()


def test_both_fighters_from_countries_without_arenas():
    """Ghana vs Nigeria, neither has an arena: only the US slot is guaranteed, the rest are closest fits."""
    w = World()
    try:
        main = w.bout("GH", "NG", red_fans=10000, blue_fans=10000)
        r = w.options(main); show(r)
        assert ids(r) == [1, 4, 2, 7, 12], ids(r)
        assert why(r, 1) == ["United States"] and why(r, 2) == ["United States"]    # both are US venues
        assert all(why(r, i) == ["Closest fit"] for i in (4, 7, 12))                # nothing else is tied to a country
        assert not any("Red corner's country" in a["why"] or "Blue corner's country" in a["why"] for a in r["options"])
    finally:
        w.close()


def test_home_country_has_arenas_but_none_can_be_sold_out():
    """Japan's arenas (12,000 and 55,000 seats) are too big for 10,000 fans, so Japan gets no slot either."""
    w = World()
    try:
        main = w.bout("JP", "MX", red_fans=5000, blue_fans=5000)
        r = w.options(main); show(r)
        assert ids(r) == [10, 3, 8, 6], ids(r)                             # only 4 arenas can be sold out
        assert not any(a["country"] == "JP" for a in r["options"])
        assert why(r, 10) == ["Blue corner's country"] and why(r, 3) == ["United States"]
    finally:
        w.close()


def test_no_arena_in_the_us_is_available():
    """Without any US arena the US slot is skipped; red and blue countries are still covered."""
    arenas = [(4, "London Big", "GB", "London", 18000), (6, "Leeds", "GB", "Leeds", 3000), (7, "Araneta", "PH", "Quezon City", 14000),
              (8, "Manila Small", "PH", "Manila", 4000), (10, "Tijuana", "MX", "Tijuana", 9000)]
    w = World(arenas=arenas)
    try:
        main = w.bout("PH", "GB", red_fans=10000, blue_fans=10000)
        r = w.options(main); show(r)
        assert ids(r) == [4, 7, 10, 8, 6], ids(r)
        assert not any(a["country"] == "US" for a in r["options"])
        assert why(r, 7) == ["Red corner's country"] and why(r, 4) == ["Blue corner's country"]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# The fan base decides which arenas are considered
# --------------------------------------------------------------------------- #
def test_zero_fans_offers_the_five_smallest_arenas():
    w = World()
    try:
        main = w.bout("GH", "GB")                                          # nobody has a career-statistics record
        r = w.options(main); show(r)
        assert r["total_fans"] == 0 and r["mode"] == "smallest"
        assert ids(r) == [6, 8, 3, 10, 12], ids(r)                         # 3,000 / 4,000 / 5,000 / 9,000 / 12,000
        assert all(a["why"] == ["Smallest arenas"] for a in r["options"])
    finally:
        w.close()


def test_fans_below_the_smallest_arena_also_fall_back():
    w = World()
    try:
        main = w.bout("US", "GB", red_fans=1500, blue_fans=1000)           # 2,500 < the smallest arena (3,000)
        r = w.options(main); show(r)
        assert r["mode"] == "smallest" and ids(r) == [6, 8, 3, 10, 12], (r["mode"], ids(r))
    finally:
        w.close()


def test_capacity_equal_to_fans_counts_as_a_sell_out():
    w = World()
    try:
        exact = w.options(w.bout("US", "GB", red_fans=1500, blue_fans=1500)); show(exact)     # 3,000 = Leeds
        assert exact["mode"] == "sellout" and ids(exact) == [6], ids(exact)
        one_short = w.options(w.bout("US", "GB", red_fans=1500, blue_fans=1499)); show(one_short)   # 2,999
        assert one_short["mode"] == "smallest" and ids(one_short) == [6, 8, 3, 10, 12]
    finally:
        w.close()


def test_fewer_than_five_arenas_can_be_sold_out():
    """Only three arenas fit 5,000 fans: three venues are offered, nothing is padded."""
    w = World()
    try:
        main = w.bout("GH", "GB", red_fans=3000, blue_fans=2000)
        r = w.options(main); show(r)
        assert ids(r) == [3, 8, 6], ids(r)
    finally:
        w.close()


def test_huge_fan_base_every_arena_qualifies():
    w = World()
    try:
        main = w.bout("GB", "PH", red_fans=500000, blue_fans=500000)
        r = w.options(main); show(r)
        assert ids(r) == [11, 9, 5, 1, 7], ids(r)                          # biggest first; GB, PH and US each covered
        assert why(r, 5) == ["Red corner's country"] and why(r, 7) == ["Blue corner's country"] and why(r, 1) == ["United States"]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Country coverage
# --------------------------------------------------------------------------- #
def test_both_corners_from_the_us_one_arena_covers_all_three_conditions():
    w = World()
    try:
        main = w.bout("US", "US", red_fans=9000, blue_fans=10000)         # 19,000
        r = w.options(main); show(r)
        assert ids(r) == [4, 2, 7, 12, 10], ids(r)
        assert sorted(why(r, 2)) == sorted(["Red corner's country", "Blue corner's country", "United States"])
    finally:
        w.close()


def test_both_corners_from_the_same_non_us_country():
    w = World()
    try:
        main = w.bout("PH", "PH", red_fans=9000, blue_fans=10000)
        r = w.options(main); show(r)
        assert ids(r) == [4, 2, 7, 12, 10], ids(r)
        assert sorted(why(r, 7)) == sorted(["Red corner's country", "Blue corner's country"])
        assert why(r, 2) == ["United States"]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Where the fans come from
# --------------------------------------------------------------------------- #
def test_comain_fighters_add_to_the_fan_base():
    w = World()
    try:
        main = w.bout("GB", "PH", red_fans=1000, blue_fans=1000)
        comain = w.bout("US", "US", red_fans=4000, blue_fans=3000)
        alone = w.options(main); show(alone)
        together = w.options(main, comain); show(together)
        assert alone["total_fans"] == 2000 and alone["mode"] == "smallest"
        assert together["total_fans"] == 9000 and len(together["fans"]) == 4 and together["mode"] == "sellout"
        assert ids(together) == [10, 3, 8, 6], ids(together)
        assert why(together, 6) == ["Red corner's country"] and why(together, 8) == ["Blue corner's country"]
    finally:
        w.close()


def test_the_latest_career_statistics_snapshot_is_used():
    w = World()
    try:
        main = w.bout("US", "GB", red_fans=None, blue_fans=None)
        bout = w.api.get_pending_bouts()[0]
        for fighter_id, snapshots in ((bout["red_fighter_id"], [8000, 1000]), (bout["blue_fighter_id"], [500, 0, 0])):
            for total in snapshots:
                w.api.add_career_statistics(fighter_id, CareerStatistics(total_fans=total))
        r = w.options(main); show(r)
        assert r["total_fans"] == 1000, r["total_fans"]                    # 1,000 (latest) + 0 (latest), not 8,000 or 500
    finally:
        w.close()


def test_a_fighter_with_no_career_record_counts_as_zero_fans():
    w = World()
    try:
        main = w.bout("US", "GB", red_fans=10000, blue_fans=None)
        r = w.options(main); show(r)
        assert r["total_fans"] == 10000 and sorted(f["fans"] for f in r["fans"]) == [0, 10000]
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Ordering and general guarantees
# --------------------------------------------------------------------------- #
def test_invariants_hold_for_many_fan_bases_and_country_pairs():
    w = World()
    try:
        for fans in (0, 2999, 3000, 4500, 9000, 14000, 19999, 20000, 21000, 60000, 5_000_000):
            for red, blue in (("GH", "NG"), ("GH", "GB"), ("US", "US"), ("PH", "JP"), ("MX", "MX")):
                r = w.options(w.bout(red, blue, red_fans=fans // 2, blue_fans=fans - fans // 2))
                caps = [a["capacity"] for a in r["options"]]
                assert r["total_fans"] == fans
                assert len(r["options"]) <= 5, (fans, red, blue)
                assert len(set(ids(r))) == len(ids(r)), "duplicate arena offered"
                if r["mode"] == "sellout":
                    assert all(c <= fans for c in caps), (fans, caps)             # only arenas that can be sold out
                    assert caps == sorted(caps, reverse=True), (fans, caps)       # closest to the fan base first
                else:
                    everything = sorted(a["capacity"] for a in w.api.get_arenas())
                    assert caps == everything[:len(caps)], (fans, caps)                 # the smallest arenas, smallest first
                    assert not [c for c in everything if c <= fans], "fell back although an arena could sell out"
    finally:
        w.close()


def test_equal_capacities_are_ordered_by_arena_id():
    arenas = [(30, "C", "US", "x", 10000), (10, "A", "US", "x", 10000), (20, "B", "GB", "x", 10000), (40, "D", "PH", "x", 10000)]
    w = World(arenas=arenas)
    try:
        sellout = w.options(w.bout("US", "GB", red_fans=25000, blue_fans=25000)); show(sellout)
        assert ids(sellout) == [10, 20, 30, 40], ids(sellout)
        smallest = w.options(w.bout("US", "GB")); show(smallest)
        assert ids(smallest) == [10, 20, 30, 40], ids(smallest)
    finally:
        w.close()


def test_a_venue_already_booked_is_kept_in_the_list():
    w = World()
    try:
        main = w.bout("GH", "GB", red_fans=6000, blue_fans=14000)
        extra = w.options(main, keep_arena_id=11); show(extra)               # Tokyo Dome is not among the 5
        assert ids(extra) == [1, 4, 2, 7, 12, 11] and why(extra, 11) == ["Currently booked"]
        already = w.options(main, keep_arena_id=1)                           # already among the 5: no duplicate
        assert ids(already) == [1, 4, 2, 7, 12]
        unknown = w.options(main, keep_arena_id=999)                         # an arena that does not exist is ignored
        assert ids(unknown) == [1, 4, 2, 7, 12]
    finally:
        w.close()


def test_fewer_than_five_arenas_in_total():
    w = World(arenas=[(1, "Only One", "US", "x", 8000), (2, "Only Two", "GB", "x", 10000)])
    try:
        big = w.options(w.bout("GH", "NG", red_fans=50000, blue_fans=50000)); show(big)
        assert ids(big) == [2, 1], ids(big)
        none_fit = w.options(w.bout("GH", "NG")); show(none_fit)
        assert none_fit["mode"] == "smallest" and ids(none_fit) == [1, 2]
    finally:
        w.close()


def test_an_empty_arena_list_does_not_crash():
    w = World(arenas=[])
    try:
        r = w.options(w.bout("GH", "GB", red_fans=10000, blue_fans=10000)); show(r)
        assert r["options"] == []
    finally:
        w.close()


def test_unknown_bouts_are_reported():
    w = World()
    try:
        main = w.bout("US", "GB", red_fans=1000, blue_fans=1000)
        for label, call in (("main", lambda: w.options(999)), ("co-main", lambda: w.options(main, 999))):
            try:
                call()
            except ValueError as exc:
                if VERBOSE:
                    print(f"  unknown {label} bout -> ValueError: {exc}")
            else:
                raise AssertionError(f"unknown {label} bout was accepted")
    finally:
        w.close()


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser(description="Manual tests for the card venue selector")
    parser.add_argument("-k", dest="pattern", default="", help="only run tests whose name contains this text")
    parser.add_argument("--quiet", action="store_true", help="don't print the venue tables")
    args = parser.parse_args()
    VERBOSE = not args.quiet

    tests = [(n, f) for n, f in sorted(globals().items(), key=lambda kv: kv[1].__code__.co_firstlineno if callable(kv[1]) and hasattr(kv[1], "__code__") else 0)
             if n.startswith("test_") and args.pattern in n]
    failures = []
    for name, test in tests:
        print(f"\n{name}")
        if test.__doc__:
            print(f"  {test.__doc__.strip().splitlines()[0]}")
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            failures.append(name)
            print(f"  FAIL  {type(exc).__name__}: {exc}")
            if VERBOSE:
                traceback.print_exc()
        else:
            print("  PASS")
    print(f"\n{len(tests) - len(failures)} of {len(tests)} passed")
    if failures:
        print("failed:", ", ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
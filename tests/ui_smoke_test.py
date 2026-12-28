"""UI smoke test: builds every tab against a throwaway tracker and refreshes it.

It uses the stand-in for PySide6 in tests/fake_qt, so it needs no display and no PySide6, and it
never touches your real data/ folder. It catches typos, wrong keys and wiring mistakes in the UI
code; it cannot show how the windows LOOK (only the real app can).

Run from the project folder (the fake must come first on PYTHONPATH):

    macOS / Linux:        PYTHONPATH=tests/fake_qt python tests/ui_smoke_test.py
    Windows PowerShell:   $env:PYTHONPATH = "tests/fake_qt"; python tests/ui_smoke_test.py
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` and `ui` can be imported

import PySide6.QtWidgets as qt_widgets  # noqa: E402

if "fake_qt" not in str(getattr(qt_widgets, "__file__", "")):
    sys.exit("This test needs the fake PySide6. Run it with PYTHONPATH=tests/fake_qt (see the docstring).")

from api.PrizeFighterAPI import CareerStatistics, NewBout, NewFighter, NewGym, SignatureTrait, Skills, Attributes  # noqa: E402
from tests.helpers import World  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


def main() -> int:
    world = World()
    try:
        api = world.api
        W = world.welterweight
        ids = [api.sign_fighter(NewFighter("Test", f"Fighter{i}", "Town", c, date(1990 + i, 1, 1 + i), 147, 66, "Orthodox", "Brawler"))
               for i, c in enumerate(["PH", "GB", "US", "US", "MX", "JP"])]
        for fid, fans in zip(ids, (8000, 4000, 4000, 3000, 0, 0)):
            if fans:
                api.add_career_statistics(fid, CareerStatistics(total_fans=fans))
        gym = api.create_gym(NewGym("Smoke Gym", "US", "Jab", 6, 6, 6))
        api.sign_contract(ids[0], gym, date(2027, 12, 6))
        api.set_champion(W, ids[0])
        saturday = world.saturday
        main_bout = api.schedule_bout(NewBout(W, ids[0], ids[1], saturday, 12, True))
        under = api.schedule_bout(NewBout(W, ids[2], ids[3], saturday, 6))
        prelim = api.schedule_bout(NewBout(W, ids[4], ids[5], saturday, 4))
        api.save_card(saturday, [(main_bout, "MAIN"), (under, "UNDERCARD"), (prelim, "PRELIMINARY")], 1, "Smoke test")
        api.record_ranking(W, [ids[0], ids[1]])
        api.record_p4p(ids[:4])

        window = MainWindow(api)
        names = []
        for name, tab in window.pages.items():
            if hasattr(tab, "refresh"):
                tab.refresh()
            names.append(name)
        print(f"OK: built and refreshed {len(names)} tabs: {', '.join(names)}")
        check_schedule_filters(window.pages["Schedule Bouts"], api, world, W)
        check_schedule_gyms(window.pages["Schedule Bouts"], api, world, W)
        check_schedule_edit(window.pages["Schedule Bouts"], api, world, W, main_bout)
        check_prefight_only_tomorrow(window.pages["Pre-fight Data"], api, world, (main_bout, under, prelim))
        check_prefight_tendencies(window.pages["Pre-fight Data"], api, main_bout)
        check_prefight_profile(window.pages["Pre-fight Data"], api, main_bout)
        check_prefight_skills(window.pages["Pre-fight Data"], api, under)   # fighters with nothing saved yet
        check_prefight_attributes(window.pages["Pre-fight Data"], api, prelim)
        check_results(window.pages["Results"], api, saturday, (main_bout, under, prelim))
        check_schedule_suspension_and_rematch(window.pages["Schedule Bouts"], api, W, ids[4], ids[5], ids[2])
        check_date_corner(window, api)
        check_rank_change()
        return 0
    finally:
        world.close()


def check_schedule_edit(tab, api, world, welterweight: int, carded_bout: int) -> None:
    """Edit selected bout loads a scheduled bout into the form; Save changes updates it; Discard leaves it;
    Swap corners swaps; a bout on a card can't be edited."""
    from PySide6.QtCore import Qt
    red, blue, stand_in = world.fighter("US"), world.fighter("GB"), world.fighter("MX")
    later = world.saturday + timedelta(days=7)
    bout_id = api.schedule_bout(NewBout(welterweight, red, blue, later, 6))
    tab.refresh()

    def select(wanted: int) -> None:
        for r in range(tab.table.rowCount()):
            if tab.table.item(r, 0).data(Qt.ItemDataRole.UserRole) == wanted:
                tab.table.selectRow(r)
                tab._on_bout_selected()
                return
        raise AssertionError(f"bout #{wanted} not listed")

    select(carded_bout)
    assert not tab.edit_bout_button.isEnabled()                  # on a card: take it off first
    select(bout_id)
    assert tab.edit_bout_button.isEnabled()
    tab.edit_bout_button.click()
    assert tab.schedule_button.text() == "Save changes" and tab.clear_button.text() == "Discard changes"
    assert not tab.weight_class.isEnabled()
    assert (tab.red.currentData(), tab.blue.currentData(), tab.rounds.currentData()) == (red, blue, 6)
    assert tab.bout_date.currentData() == later.isoformat()
    tab.blue.setCurrentIndex(tab.blue.findData(stand_in))
    tab.rounds.setCurrentIndex(tab.rounds.findData(8))
    tab.schedule_button.click()                                  # confirm pop-up auto-accepted in the fake
    saved = next(b for b in api.get_pending_bouts() if b["bout_id"] == bout_id)
    assert (saved["blue_fighter_id"], saved["scheduled_rounds"]) == (stand_in, 8), saved
    assert tab.schedule_button.text() == "Schedule bout" and tab.weight_class.isEnabled()
    assert tab.message_label.text().startswith(f"Saved bout #{bout_id}"), tab.message_label.text()

    select(bout_id)
    tab.edit_bout_button.click()
    tab.swap_button.click()
    assert (tab.red.currentData(), tab.blue.currentData()) == (stand_in, red)
    tab.clear_button.click()                                     # Discard changes
    kept = next(b for b in api.get_pending_bouts() if b["bout_id"] == bout_id)
    assert (kept["red_fighter_id"], kept["blue_fighter_id"]) == (red, stand_in)
    assert tab.schedule_button.text() == "Schedule bout" and "Discarded" in tab.message_label.text()
    api.cancel_bout(bout_id)                                     # leave the rest of the smoke test as it was
    tab.refresh()
    print("OK: schedule edit: load a scheduled bout, Save changes (replacement + rounds), Swap corners, Discard; carded bouts locked.")


def check_schedule_gyms(tab, api, world, welterweight: int) -> None:
    """The Gym row (name, end date when it ends soon, '-' without a contract) and GYM_POLICY."""
    import ui.tabs.schedule_bouts_tab as schedule
    from PySide6.QtWidgets import QMessageBox
    a, b, c = world.fighter("US"), world.fighter("GB"), world.fighter("MX")
    gym = api.create_gym(NewGym("Shared Gym", "US", "Jab", 5, 5, 5))
    api.sign_contract(a, gym, date(2027, 2, 1))     # ends within GYM_ENDING_MONTHS of 7 Dec 2026
    api.sign_contract(b, gym, date(2028, 5, 1))
    tab.refresh()
    tab.weight_class.setCurrentIndex(tab.weight_class.findData(welterweight))
    tab.bout_date.setCurrentIndex(0)
    tab.red.setCurrentIndex(tab.red.findData(a))
    tab.blue.setCurrentIndex(tab.blue.findData(b))
    assert "Shared Gym" in tab._red_stats["gym"].text() and "(01 Feb 2027)" in tab._red_stats["gym"].text()
    # weight, right under the stars: same weight -> no gap; b 2 lbs lighter (test-only edit) -> no gap while
    # SHOW_WEIGHT_GAP is off, "(+2 lbs)" on a only once it is on
    assert tab._red_stats["weight"].text() == tab._blue_stats["weight"].text() == "Weight: 147 lbs"
    import sqlite3
    with sqlite3.connect(api._db_path) as conn:
        conn.execute("UPDATE fighters SET weight_lbs = 145 WHERE fighter_id = ?", (b,))     # still a welterweight
    tab._on_weight_class_changed(keep_corners=True)
    assert tab._blue_stats["weight"].text() == "Weight: 145 lbs", tab._blue_stats["weight"].text()
    assert not schedule.SHOW_WEIGHT_GAP and tab._red_stats["weight"].text() == "Weight: 147 lbs"
    schedule.SHOW_WEIGHT_GAP = True
    tab._update_comparison()
    assert tab._blue_stats["weight"].text() == "Weight: 145 lbs", tab._blue_stats["weight"].text()
    assert tab._red_stats["weight"].text().startswith("Weight: 147 lbs") and "(+2 lbs)" in tab._red_stats["weight"].text()
    schedule.SHOW_WEIGHT_GAP = False
    # star rating: a has no attributes yet; give b a record of 63 points -> 3.6 stars
    assert tab._red_stars.value is None and tab._red_star_note.text() == "no attributes yet"
    api.add_attributes(b, Attributes(*[6.0] * 5, *[5.5] * 6))
    tab._update_comparison()
    assert abs(tab._blue_stars.value - 3.6) < 1e-9 and tab._blue_star_note.text() == ""
    assert tab._blue_stars.toolTip().startswith("3.60 of 6 stars (60%")
    assert "Shared Gym" in tab._blue_stats["gym"].text() and "2028" not in tab._blue_stats["gym"].text()
    assert "can't be booked" in tab.gym_note.text(), tab.gym_note.text()
    assert not tab.schedule_button.isEnabled() and "GYM_POLICY" in tab.schedule_button.toolTip()
    before, calls = len(api.get_pending_bouts()), len(QMessageBox.calls)
    tab._schedule_bout()                                         # refused with the policy on
    assert len(api.get_pending_bouts()) == before and "same gym" in QMessageBox.calls[calls][2]
    tab.blue.setCurrentIndex(tab.blue.findData(c))
    assert tab._blue_stats["gym"].text() == "Gym: -" and tab.gym_note.text() == ""
    assert tab.schedule_button.isEnabled() and tab.schedule_button.toolTip() == ""
    schedule.GYM_POLICY = False
    try:
        tab.blue.setCurrentIndex(tab.blue.findData(b))
        assert "can't" not in tab.gym_note.text() and "Shared Gym" in tab.gym_note.text()
        assert tab.schedule_button.isEnabled()
    finally:
        schedule.GYM_POLICY = True
    tab._reset_form()
    print("OK: schedule gyms: gym row (end date when ending soon, '-' without), same-gym note, GYM_POLICY refuses.")


def check_schedule_suspension_and_rematch(tab, api, welterweight: int, loser: int, winner: int, other: int) -> None:
    """After the prelim (loser stopped by winner on fight night): the loser's suspension disables Schedule bout for
    a date before it clears (reason in the tooltip) and enables it from the clearing date; the pair is a rematch
    ('fight II', with the first meeting's date and result), another opponent isn't."""
    from ui.tabs import schedule_bouts_tab as schedule
    fight_night = api.get_in_game_date()
    api.set_in_game_date(fight_night + timedelta(days=2))         # scheduling is closed on a Saturday
    tab.refresh()
    tab.weight_class.setCurrentIndex(tab.weight_class.findData(welterweight))
    tab.red.setCurrentIndex(tab.red.findData(loser))
    tab.blue.setCurrentIndex(tab.blue.findData(other))
    cleared = api.get_medical_suspension(loser)["cleared_on"]
    dates = [tab.bout_date.itemData(i) for i in range(tab.bout_date.count()) if tab.bout_date.itemData(i)]
    too_soon, clear = [d for d in dates if d < cleared], [d for d in dates if d >= cleared]
    assert too_soon and clear, (dates, cleared)
    tab.bout_date.setCurrentIndex(tab.bout_date.findData(too_soon[0]))
    assert "medical suspension" in tab.gym_note.text() and not tab.schedule_button.isEnabled()
    assert "medical suspension until" in tab.schedule_button.toolTip(), tab.schedule_button.toolTip()
    assert "Rematch" not in tab.gym_note.text()
    tab.bout_date.setCurrentIndex(tab.bout_date.findData(clear[0]))
    assert tab.schedule_button.isEnabled() and "medical suspension" not in tab.gym_note.text()
    tab.blue.setCurrentIndex(tab.blue.findData(winner))
    note = tab.gym_note.text()
    assert "this would be fight II." in note and "won by TKO in round 2" in note, note
    assert schedule.roman(3) == "III" and schedule.roman(4) == "IV" and schedule.roman(9) == "IX"
    tab._reset_form()
    api.set_in_game_date(fight_night)
    tab.refresh()
    print("OK: schedule suspension and rematch: Schedule bout off while too soon (tooltip says why); 'fight II' note.")


def check_schedule_filters(tab, api, world, welterweight: int) -> None:
    """Division, Date, Title and Status filters narrow the upcoming bouts; Show all brings them back."""
    middleweight = next(c["weight_class_id"] for c in api.get_weight_classes() if c["name"] == "Middleweight")
    mids = [api.sign_fighter(NewFighter("Test", f"Middle{i}", "Town", "GB", date(1991, 2, 1 + i), 160, 72, "Orthodox", "Brawler"))
            for i in range(2)]
    api.record_ranking(middleweight, mids)                     # so December's rankings stay complete
    later = world.saturday + timedelta(days=7)
    api.schedule_bout(NewBout(middleweight, mids[0], mids[1], later, 8))
    api.schedule_bout(NewBout(welterweight, world.fighter("US"), world.fighter("GB"), later, 4))   # scheduled, not on a card
    tab.refresh()

    def shown():
        return [tab.table.item(r, 1).text() for r in range(tab.table.rowCount())]

    assert len(shown()) == 5 and tab.count_label.text() == "5 bout(s) not yet completed", tab.count_label.text()
    assert [tab.status_filter.itemText(i) for i in range(tab.status_filter.count())] == ["All", "Scheduled", "Evented"]
    tab.division_filter.setCurrentIndex(tab.division_filter.findData(middleweight))
    assert shown() == ["Middleweight"] and tab.count_label.text() == "Showing 1 of 5 bout(s)"
    tab.division_filter.setCurrentIndex(tab.division_filter.findData(welterweight))
    assert len(shown()) == 4
    tab.title_filter.setCurrentIndex(tab.title_filter.findData(True))
    assert len(shown()) == 1 and tab.table.item(0, 5).text() == "Yes"
    tab.title_filter.setCurrentIndex(tab.title_filter.findData(False))
    assert len(shown()) == 3
    tab.status_filter.setCurrentIndex(tab.status_filter.findData("evented"))
    assert len(shown()) == 2                                   # the two non-title bouts on the card
    tab.date_filter.setCurrentIndex(tab.date_filter.findData(later.isoformat()))
    assert shown() == [] and tab.count_label.text() == "Showing 0 of 5 bout(s)"
    tab.refresh()                                              # picks survive a refresh
    assert tab.status_filter.currentData() == "evented" and tab.date_filter.currentData() == later.isoformat()
    tab.reset_filters_button.click()
    assert len(shown()) == 5 and tab.division_filter.currentText() == "All"
    print("OK: schedule filters: date, division, title, status (above their columns), kept on refresh, Show all.")


def check_prefight_only_tomorrow(tab, api, world, card: tuple[int, int, int]) -> None:
    """Only the Friday before a card lists bouts, and only that card's (not a later card's)."""
    later_red, later_blue = (world.fighter("US") for _ in range(2))
    next_saturday = world.saturday + timedelta(days=14)     # a card two weeks later
    later = api.schedule_bout(NewBout(world.welterweight, later_red, later_blue, next_saturday, 4))
    api.save_card(next_saturday, [(later, "MAIN")], 1, "Next week")
    tab.refresh()                                            # Monday: nothing to prepare
    assert tab.bout_combo.count() == 0, tab.bout_combo.count()
    assert "Friday before a card" in tab.banner.text(), tab.banner.text()
    api.set_in_game_date(world.saturday - timedelta(days=1))  # the Friday before the card
    tab.refresh()
    listed = [tab.bout_combo.itemData(i) for i in range(tab.bout_combo.count())]
    assert listed == list(card), listed                      # running order, and not the later card's bout
    assert "tomorrow's card" in tab.banner.text(), tab.banner.text()
    print("OK: pre-fight lists only the next day's bouts (none on Monday, 3 on the Friday, not a later card's)")


def check_prefight_tendencies(tab, api, bout_id: int) -> None:
    """Drive the Tendencies section like a user would: slider, spin box, indicators, save, clear."""
    import ui.tabs.prefight_data_tab as module
    listed = [tab.bout_combo.itemText(i).split("  -  ")[1].split(":")[0] for i in range(tab.bout_combo.count())]
    assert listed == ["Main", "Undercard", "Prelim"], listed           # the card's running order
    tab.bout_combo.setCurrentIndex(tab.bout_combo.findData(bout_id))
    red, blue = tab.red.tendency_rows, tab.blue.tendency_rows
    assert len(red) == 9 and all(row.value() == 50 for row in red.values())
    assert tab.red_indicators["Tendencies"].state == "red"
    assert "starts at 50" in tab.red.tendency_note.text()

    red["body_head"].slider.setValue(30)                           # drag a slider: the spin box follows
    assert red["body_head"].spin.value() == 30
    blue["counter_aggressive_second_half"].spin.setValue(87)      # type an exact value: the slider follows
    assert blue["counter_aggressive_second_half"].slider.value() == 87
    assert tab.red_indicators["Tendencies"].state == "green" and tab.blue_indicators["Tendencies"].state == "green"
    assert not tab.save_button.isEnabled()                         # Attributes are still red (all 0.5)

    tab.red.skills_form.level_spin.setValue(1)                     # (debut fighters: their skills could stay as they are)
    tab.blue.skills_form.level_spin.setValue(2)
    for panel in (tab.red, tab.blue):                              # Attributes start red: enter one
        panel.attributes_form.spins["chin"].setValue(6.0)
    tab.save_button.click()
    assert [api.get_tendencies(f).body_head for f in (tab._current_bout()["red_fighter_id"],)] == [30]
    assert tab.red_indicators["Tendencies"].state == "amber", tab.red_indicators["Tendencies"].state
    assert "Loaded from the record of" in tab.blue.tendency_note.text()
    print(f"OK: pre-fight Tendencies: slider/spin box stay in step; red -> green -> saved -> amber. "
          f"Status: {tab.status_label.text()}")
    assert tab.status_label.text().startswith("Pre-fight data linked")
    tab.next_button.click()                                        # another bout: the save message goes
    assert tab.status_label.text() == module.SAVE_HINT
    tab.previous_button.click()
    print("OK: pre-fight: bouts in card order; changing bout clears the last save message.")

    red["speed_power"].slider.setValue(10)
    assert tab.red_indicators["Tendencies"].state == "green"
    tab.clear_button.click()                                       # Clear puts the loaded record back
    assert red["speed_power"].value() == 50 and tab.red_indicators["Tendencies"].state == "amber"
    print("OK: pre-fight Tendencies: Clear goes back to the loaded record (amber).")


def check_rank_change() -> None:
    """The rankings' Chg column: up green, down red, new green, same '-'."""
    from ui.widgets import RANK_DOWN_COLOUR, RANK_UP_COLOUR, rank_change
    assert rank_change(5, 2) == ("▲3", RANK_UP_COLOUR) and rank_change(1, 4) == ("▼3", RANK_DOWN_COLOUR)
    assert rank_change(None, 7) == ("NEW", RANK_UP_COLOUR) and rank_change(6, 6) == ("-", None)
    print("OK: rankings Chg: ▲ up, ▼ down, NEW, '-' unchanged.")


def check_date_corner(window, api) -> None:
    """The top-right date and Next day button: advance when nothing is due; otherwise list it and offer the tab."""
    from datetime import date
    from PySide6.QtWidgets import QMessageBox
    window.refresh_date()                                   # Saturday, every result recorded: free
    assert window.next_day_button.text() == "Next day >" and window.date_label.text() == "Sat 12 Dec 2026"
    window.advance_date()
    window.advance_date()
    assert window.date_label.text() == "Fri 18 Dec 2026"   # Monday 14 -> Friday 18 (December already ranked)
    division = api.get_weight_class_for(147)["weight_class_id"]
    a, b = [f["fighter_id"] for f in api.get_eligible_fighters(division) if not f.get("booked_bout_date")][:2]
    bout = api.schedule_bout(NewBout(division, a, b, date(2026, 12, 19), 4))
    api.save_card(date(2026, 12, 19), [(bout, "MAIN")], 1)
    window.refresh_date()
    assert window.next_day_button.text() == "Next day (1 to do)" and "pre-fight data" in window.next_day_button.toolTip()
    QMessageBox.auto_confirm = True
    window.advance_date()                                   # refused: the pop-up offers the tab
    assert api.get_in_game_date() == date(2026, 12, 18)
    assert window.tabs.tabText(window.tabs.currentIndex()) == "Pre-fight Data"
    api.set_in_game_date(date(2026, 12, 19))                # Settings may still jump (unchecked)...
    window.settings_tab.on_date_changed()                   # ...and tells the corner
    assert window.date_label.text() == "Sat 19 Dec 2026" and "result" in window.next_day_button.toolTip()
    print("OK: date corner: advances when free; when not, lists what's left and opens its tab; follows Settings.")


def check_results(tab, api, saturday, bouts) -> None:
    """The Results tab: closed before fight night; SPECTATE grids follow the result; TOTAL refuses cards that
    disagree; SIMULATED records only the result; records are updated; Clear asks first."""
    from PySide6.QtWidgets import QMessageBox
    import ui.tabs.results_tab as module
    main_bout, under, prelim = bouts
    tab.refresh()
    assert not tab.event_open and not tab.mode_buttons["SPECTATE"].isEnabled()      # Monday: not fight night
    api.set_in_game_date(saturday)
    tab.refresh()
    assert tab.event_open and tab.current_bout()["bout_id"] == main_bout
    assert tab.mode_buttons["SPECTATE"].isEnabled() and not tab.pages.isEnabled()    # no mode chosen yet

    # SPECTATE, 12-round title bout: a KO in round 3
    tab.choose_mode("SPECTATE")
    tab.winner_combo.setCurrentIndex(tab.winner_combo.findData("red"))
    assert len(tab.score_spins) == 3 * 2 * 12 and len(tab.punch_spins) == 2 * 19 * 12     # a decision: all 12 rounds
    tab.score_spins[(1, 1, "blue")].setValue(8)
    tab.method_combo.setCurrentIndex(tab.method_combo.findText("KO"))
    tab.end_round_spin.setValue(3)
    assert sorted({k[1] for k in tab.score_spins}) == [1, 2] and sorted({k[1] for k in tab.punch_spins}) == [1, 2, 3]
    assert tab.score_spins[(1, 1, "blue")].value() == 8                                  # kept through the rebuild
    tab.time_edit.setText("1'05\"00")
    red_id = tab.current_bout()["red_fighter_id"]
    before = api.get_record_for_fighter(red_id)
    tab.punch_spins[(red_id, 2, "jab", "landed")].setValue(30)                          # more than thrown (0)
    calls = len(QMessageBox.calls)
    tab.save_button.click()
    assert len(QMessageBox.calls) == calls + 1 and "landed (30) is more than thrown" in QMessageBox.calls[-1][2]
    tab.punch_spins[(red_id, 2, "jab", "thrown")].setValue(45)
    assert "don't add up to head + body" in tab.punch_note.text() and "Red R2 landed (30 by type, 0 head + body)" in tab.punch_note.text()
    calls = len(QMessageBox.calls)
    tab.save_button.click()                                                               # refused: no target given
    assert len(QMessageBox.calls) == calls + 1 and "don't add up to head + body" in QMessageBox.calls[-1][2]
    tab.punch_spins[(red_id, 2, "head", "landed")].setValue(30)                         # every jab was to the head
    tab.punch_spins[(red_id, 2, "head", "thrown")].setValue(45)
    assert tab.punch_note.text() == module.PUNCH_NOTE
    assert tab.punch_total_labels[(red_id, "jab")].text() == "30 / 45"
    blue_id = tab.current_bout()["blue_fighter_id"]
    tab.punch_spins[(blue_id, 1, "knockdowns", None)].setValue(1)                       # blue down in round 1
    assert "R1 must be 10-8" in tab.score_note.text() and "judges 2, 3" in tab.score_note.text()   # judge 1 has 10-8
    calls = len(QMessageBox.calls)
    tab.save_button.click()
    assert len(QMessageBox.calls) == calls + 1 and "Round 1:" in QMessageBox.calls[-1][2]
    for judge in (2, 3):
        tab.score_spins[(judge, 1, "blue")].setValue(8)
    assert "Knockdowns" not in tab.score_note.text()
    calls = len(QMessageBox.calls)
    tab.save_button.click()                                                               # refused: no prize money typed
    assert len(QMessageBox.calls) == calls + 1 and "no prize money" in QMessageBox.calls[-1][2]
    for corner, prize in (("red", 600), ("blue", 300)):
        tab.aftermath_spins[corner]["prize_money"].setValue(prize)
    tab.save_button.click()
    after = api.get_record_for_fighter(red_id)
    assert (after["wins"], after["ko_wins"]) == (before["wins"] + 1, before["ko_wins"] + 1)
    saved = api.get_bout_result(main_bout)
    assert (saved["method"], saved["end_round"], saved["stoppage_time_cs"], len(saved["scorecards"])) == ("KO", 3, 6500, 6)
    assert saved["clock_speed"] == "DOUBLE"                                               # the default
    print(f"OK: Results SPECTATE: grids follow the result (kept values), landed > thrown refused, saved. "
          f"Status: {tab.status_label.text()}")

    # TOTAL, the undercard: a draw whose cards don't agree is refused, then fixed
    assert tab.current_bout()["bout_id"] == under and tab.mode is None                   # moved on by itself
    tab.choose_mode("TOTAL")
    assert tab.clock_combo.isEnabled() and tab.clock_combo.currentData() == "DOUBLE"     # back to the default
    tab.clock_combo.setCurrentIndex(tab.clock_combo.findData("NORMAL"))
    for corner in ("red", "blue"):
        tab.aftermath_spins[corner]["prize_money"].setValue(250)
        fighter = tab.current_bout()[f"{corner}_fighter_id"]
        for field in ("jab", "head"):                                                    # 10 of 40 jabs, all to the head
            tab.punch_spins[(fighter, None, field, "thrown")].setValue(40)
            tab.punch_spins[(fighter, None, field, "landed")].setValue(10)
    tab.winner_combo.setCurrentIndex(tab.winner_combo.findData("DRAW"))
    assert len(tab.score_spins) == 6 and tab.score_spins[(1, None, "red")].value() == 60   # totals start at 10 x rounds
    tab.score_spins[(1, None, "blue")].setValue(57)                                       # judge 1 has red ahead: 1-0-2 is still a draw
    tab.score_spins[(2, None, "red")].setValue(56)                                        # judge 2 blue: 1-1-1, a draw
    tab.score_spins[(3, None, "blue")].setValue(58)                                       # judge 3 red: 2-1, a split decision
    assert [tab.method_combo.itemData(i) for i in range(tab.method_combo.count())] == ["UD", "SD", "MD"]   # a draw is a decision
    tab.method_combo.setCurrentIndex(tab.method_combo.findData("SD"))
    tab.save_button.click()
    assert "say SD for the red corner, not a split draw" in QMessageBox.calls[-1][2]
    tab.score_spins[(3, None, "blue")].setValue(60)                                       # judge 3 even: a split draw
    tab.save_button.click()
    saved = api.get_bout_result(under)
    assert (saved["method"], saved["draw_type"], saved["clock_speed"]) == ("DRAW", "SD", "NORMAL"), saved
    assert "draw (split draw)" in tab.status_label.text()
    print("OK: Results TOTAL: cards that disagree with a draw refused, then saved.")


    # SIMULATED, the prelim: only the result; the detail pages stay off
    tab.choose_mode("SIMULATED")
    assert len(tab.score_spins) == len(tab.punch_spins) == 0
    tab.winner_combo.setCurrentIndex(tab.winner_combo.findData("blue"))
    tab.method_combo.setCurrentIndex(tab.method_combo.findText("TKO"))
    tab.end_round_spin.setValue(2)
    assert not tab.time_edit.isEnabled() and not tab.clock_combo.isEnabled()              # not played: no clock
    QMessageBox.auto_confirm = False
    tab.clear_button.click()                                                               # declined: nothing cleared
    assert tab.end_round_spin.value() == 2
    QMessageBox.auto_confirm = True
    tab.save_button.click()
    saved = api.get_bout_result(prelim)
    assert (saved["recording_mode"], saved["method"], saved["end_round"], saved["stoppage_time_cs"]) == ("SIMULATED", "TKO", 2, None)
    assert saved["clock_speed"] is None
    assert "all recorded" in tab.card_combo.itemText(tab.card_combo.currentIndex()) and not tab.save_button.isEnabled()
    print("OK: Results SIMULATED: result only, Clear asks first; the event shows 'all recorded'.")

    # Undo on fight night: the prelim's saved result is taken back, the bout opens again; then it is saved again
    assert tab.undo_button.isEnabled() and not tab.save_button.isEnabled()
    QMessageBox.auto_confirm = False
    tab.undo_button.click()                                                                # declined: nothing undone
    assert api.get_bout_result(prelim) is not None
    QMessageBox.auto_confirm = True
    tab.undo_button.click()
    assert api.get_bout_result(prelim) is None and "Undone:" in tab.status_label.text(), tab.status_label.text()
    assert not tab.undo_button.isEnabled() and all(b.isEnabled() for b in tab.mode_buttons.values())
    tab.choose_mode("SIMULATED")
    tab.winner_combo.setCurrentIndex(tab.winner_combo.findData("blue"))
    tab.method_combo.setCurrentIndex(tab.method_combo.findText("TKO"))
    tab.end_round_spin.setValue(2)
    tab.save_button.click()
    assert api.get_bout_result(prelim)["method"] == "TKO"
    print("OK: Results Undo: asks first, removes the saved result on fight night, and the bout records again.")


def check_prefight_profile(tab, api, bout_id: int) -> None:
    """The tale of the tape: read-only, champion in gold, rank, debut; saved with the pre-fight data (amber now)."""
    import ui.tabs.prefight_data_tab as module

    tab.bout_combo.setCurrentIndex(tab.bout_combo.findData(bout_id))
    red, blue = tab.red.profile_view.values, tab.blue.profile_view.values
    assert "CHAMPION" in red["Rank"].text() and module.CHAMPION_COLOUR in red["Rank"].text()
    assert blue["Rank"].text() == "#2"
    assert "debut" in red["Record"].text() and module.DEBUT_COLOUR in red["Record"].text()
    spins = tab.red.profile_view.spins
    assert spins["Weight"].value() == 147 and spins["Reach"].value() == 66
    assert not spins["Weight"].isEnabled() and not spins["Reach"].isEnabled()
    assert red["Age"].text() == "36 years, 11 months", red["Age"].text()     # born 1 Jan 1990, today 7 Dec 2026
    assert "Welterweight rankings" in tab.red.profile_view.source.text()
    assert tab.red_indicators["Profile"].state == "amber"          # saved by the Tendencies check's Save
    saved = api.get_bout_profiles(bout_id)
    assert [(r["rank"], r["is_champion"], r["age_months"]) for r in saved] == [(1, 1, 443), (2, 0, 431)], saved

    links = api.get_bout_prefight(bout_id)                         # the Save linked the bout to the rows used
    assert [e["corner"] for e in links] == ["red", "blue"] and links[0]["skills"]["level"] == 1
    assert links[0]["tendencies"]["body_head"] == 30 and links[0]["profile"]["rank"] == 1

    sample = api.get_prefight_profile_baseline(bout_id, tab._current_bout()["red_fighter_id"]).current
    from dataclasses import replace
    html = module.record_html(replace(sample, wins=12, losses=3, draws=1, ko_wins=9))
    assert all(x in html for x in (">12<", ">3<", ">1<", ", 9 KO", module.WINS_COLOUR, module.LOSSES_COLOUR, module.DRAWS_COLOUR))
    assert module.DRAWS_COLOUR not in module.record_html(replace(sample, wins=12, losses=3, draws=0, ko_wins=9))
    assert module.rank_html(replace(sample, is_champion=False, rank=None)) == "-"
    print("OK: pre-fight Profile: champion, rank, debut, weight, reach, age; saved with the bout (amber); "
          "record colours and draws only when there are some.")


def check_prefight_attributes(tab, api, bout_id: int) -> None:
    """Drive the Attributes section: 0.5 start, snapping to halves, bar colour bands, save, clear."""
    tab.bout_combo.setCurrentIndex(tab.bout_combo.findData(bout_id))
    form = tab.red.attributes_form
    red_id = tab._current_bout()["red_fighter_id"]
    assert len(form.spins) == 11 and form.values() == Attributes()      # fighter 4: nothing recorded
    assert tab.red_indicators["Attributes"].state == "red" and "starts at 0.5" in tab.red.attributes_note.text()

    import ui.tabs.prefight_data_tab as module
    colours = {}
    for value in (3.5, 4.0, 7.0, 7.5, 9.5, 10.0):
        form.spins["speed"].setValue(value)
        colours[value] = module.attribute_colour(form.bars["speed"].value)
    assert colours == {3.5: "#d32f2f", 4.0: "#f9a825", 7.0: "#f9a825", 7.5: "#43a047", 9.5: "#43a047", 10.0: "#1b5e20"}, colours
    form.spins["cross"].setValue(6.3)                              # typed off-step: snapped to 6.5
    assert form.spins["cross"].value() == 6.5 and form.bars["cross"].value == 6.5
    assert tab.red_indicators["Attributes"].state == "green"

    for panel in (tab.red, tab.blue):                              # the other built sections start red too
        panel.skills_form.level_spin.setValue(1)
        panel.tendency_rows["body_head"].spin.setValue(20)
    tab.blue.attributes_form.spins["chin"].setValue(9.0)
    tab.save_button.click()
    saved = api.get_attributes(red_id)
    assert saved == Attributes(speed=10.0, cross=6.5), saved
    assert tab.red_indicators["Attributes"].state == "amber" and "Loaded from the record" in tab.red.attributes_note.text()
    form.spins["chin"].setValue(8.0)
    tab.clear_button.click()
    assert form.values() == saved and tab.red_indicators["Attributes"].state == "amber"
    print(f"OK: pre-fight Attributes: 0.5 start, half steps, colour bands, save -> amber, clear. "
          f"Status: {tab.status_label.text()}")


def check_prefight_skills(tab, api, bout_id: int) -> None:
    """Drive the Skills section: XP range per level, level 10 / trait level 5 locks, trait groups in order."""
    tab.bout_combo.setCurrentIndex(tab.bout_combo.findData(bout_id))
    form = tab.red.skills_form
    assert tab.red_indicators["Skills"].state == "green"          # a debut fighter: level 0, no traits is right
    assert "Debut" in tab.red_indicators["Skills"].toolTip()
    assert form.values() == Skills() and "level 0" in tab.red.skills_note.text()
    assert form.xp_spin._hi == 100 and form.xp_bar.text() == "0 / 100"
    assert not form.trait_combos[1].isEnabled() and not form.trait_level_spins[0].isEnabled()

    form.level_spin.setValue(3)
    form.xp_spin.setValue(250)
    assert form.xp_spin._hi == 400 and form.xp_bar.text() == "250 / 400"
    assert tab.red_indicators["Skills"].state == "green"
    form.level_spin.setValue(1)                                    # XP is clamped to the smaller bar
    assert form.xp_spin.value() == 200 and form.xp_bar.text() == "200 / 200"
    form.level_spin.setValue(10)                                   # top level: 1000/1000, XP locked
    assert form.xp_spin.value() == 1000 and not form.xp_spin.isEnabled() and form.xp_bar.maxed

    combos, levels, xps = form.trait_combos, form.trait_level_spins, form.trait_xp_spins
    combos[0].setCurrentIndex(combos[0].findData("Heart"))
    assert combos[1].isEnabled() and not combos[2].isEnabled() and levels[0].isEnabled()
    combos[1].setCurrentIndex(combos[1].findData("Iron Jaw"))
    levels[1].setValue(5)                                          # trait top level: 10/10, XP locked
    assert xps[1].value() == 10 and not xps[1].isEnabled()
    combos[2].setCurrentIndex(combos[2].findData("Wolverine"))
    combos[0].setCurrentIndex(0)                                   # clearing group 1 clears 2 and 3
    assert [c.currentData() for c in combos] == [None, None, None, None]
    assert not combos[1].isEnabled() and not levels[0].isEnabled()
    combos[0].setCurrentIndex(combos[0].findData("Rage"))
    levels[0].setValue(2)
    xps[0].setValue(7)
    assert form.values() == Skills(10, 1000, (SignatureTrait("Rage", 2, 7), None, None, None))

    for panel in (tab.red, tab.blue):                              # their tendencies and attributes start red too
        panel.tendency_rows["body_head"].spin.setValue(10)
        panel.attributes_form.spins["jab"].setValue(3.0)
    tab.blue.skills_form.xp_spin.setValue(20)
    tab.save_button.click()
    red_id = tab._current_bout()["red_fighter_id"]
    assert api.get_skills(red_id) == Skills(10, 1000, (SignatureTrait("Rage", 2, 7), None, None, None)), api.get_skills(red_id)
    assert tab.red_indicators["Skills"].state == "amber" and "Loaded from the record" in tab.red.skills_note.text()
    assert form.values() == api.get_skills(red_id)                 # reloaded from the database as saved
    print(f"OK: pre-fight Skills: XP ranges, level-10 and trait-level-5 locks, trait groups in order, save -> amber. "
          f"Status: {tab.status_label.text()}")


if __name__ == "__main__":
    sys.exit(main())

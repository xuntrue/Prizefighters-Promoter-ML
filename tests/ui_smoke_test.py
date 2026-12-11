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
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so `api` and `ui` can be imported

import PySide6.QtWidgets as qt_widgets  # noqa: E402

if "fake_qt" not in str(getattr(qt_widgets, "__file__", "")):
    sys.exit("This test needs the fake PySide6. Run it with PYTHONPATH=tests/fake_qt (see the docstring).")

from api.PrizeFighterAPI import CareerStatistics, NewBout, NewFighter, NewGym, SignatureTrait, Skills  # noqa: E402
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
        api.schedule_bout(NewBout(W, ids[4], ids[5], saturday, 4))
        api.save_card(saturday, [(main_bout, "MAIN"), (under, "UNDERCARD")], 1, "Smoke test")
        api.record_ranking(W, [ids[0], ids[1]])
        api.record_p4p(ids[:4])

        window = MainWindow(api)
        names = []
        for name, tab in window.tabs._tabs:
            if hasattr(tab, "refresh"):
                tab.refresh()
            names.append(name)
        print(f"OK: built and refreshed {len(names)} tabs: {', '.join(names)}")
        check_prefight_tendencies(dict(window.tabs._tabs)["Pre-fight Data"], api, main_bout)
        check_prefight_skills(dict(window.tabs._tabs)["Pre-fight Data"], api, under)   # fighters with nothing saved yet
        return 0
    finally:
        world.close()


def check_prefight_tendencies(tab, api, bout_id: int) -> None:
    """Drive the Tendencies section like a user would: slider, spin box, indicators, save, clear."""
    import ui.tabs.prefight_data_tab as module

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
    assert not tab.save_button.isEnabled()                         # Profile/Attributes/Skills are still red

    module.TREAT_UNBUILT_SECTIONS_AS_READY = True                   # pretend they're built, to try Save
    tab.red.skills_form.level_spin.setValue(1)                     # Skills starts red too: give both a level
    tab.blue.skills_form.level_spin.setValue(2)
    tab.save_button.click()
    assert [api.get_tendencies(f).body_head for f in (tab._current_bout()["red_fighter_id"],)] == [30]
    assert tab.red_indicators["Tendencies"].state == "amber", tab.red_indicators["Tendencies"].state
    assert "Loaded from the record of" in tab.blue.tendency_note.text()
    print(f"OK: pre-fight Tendencies: slider/spin box stay in step; red -> green -> saved -> amber. "
          f"Status: {tab.status_label.text()}")

    red["speed_power"].slider.setValue(10)
    assert tab.red_indicators["Tendencies"].state == "green"
    tab.clear_button.click()                                       # Clear puts the loaded record back
    assert red["speed_power"].value() == 50 and tab.red_indicators["Tendencies"].state == "amber"
    module.TREAT_UNBUILT_SECTIONS_AS_READY = False
    print("OK: pre-fight Tendencies: Clear goes back to the loaded record (amber).")


def check_prefight_skills(tab, api, bout_id: int) -> None:
    """Drive the Skills section: XP range per level, level 10 / trait level 5 locks, trait groups in order."""
    import ui.tabs.prefight_data_tab as module

    tab.bout_combo.setCurrentIndex(tab.bout_combo.findData(bout_id))
    form = tab.red.skills_form
    assert tab.red_indicators["Skills"].state == "red"            # nothing recorded: level 0, no traits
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

    module.TREAT_UNBUILT_SECTIONS_AS_READY = True
    for panel in (tab.red, tab.blue):                              # their tendencies start red too
        panel.tendency_rows["body_head"].spin.setValue(10)
    tab.blue.skills_form.xp_spin.setValue(20)
    tab.save_button.click()
    red_id = tab._current_bout()["red_fighter_id"]
    assert api.get_skills(red_id) == Skills(10, 1000, (SignatureTrait("Rage", 2, 7), None, None, None)), api.get_skills(red_id)
    assert tab.red_indicators["Skills"].state == "amber" and "Loaded from the record" in tab.red.skills_note.text()
    assert form.values() == api.get_skills(red_id)                 # reloaded from the database as saved
    module.TREAT_UNBUILT_SECTIONS_AS_READY = False
    print(f"OK: pre-fight Skills: XP ranges, level-10 and trait-level-5 locks, trait groups in order, save -> amber. "
          f"Status: {tab.status_label.text()}")


if __name__ == "__main__":
    sys.exit(main())

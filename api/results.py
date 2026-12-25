"""Bout results: the `completed` stage.

A result can only be recorded on the day of the bout (the in-game date must equal the card's date),
for a bout that is on a card and not completed yet. Saving it, in one transaction:
* stores the result, and (depending on the recording mode) the scorecards, punch statistics and aftermath;
* updates both fighters' professional records (win/KO win/loss/draw);
* writes each fighter's new career statistics, tendencies and skills (XP) records from the bout (SPECTATE/TOTAL, when the
  Friday pre-fight data is still the newest: see api/post_bout.py);
* moves the bout to `completed`.

Recording modes (how much of the bout the user saw):
* SPECTATE:  watched it all; scorecards and punch statistics round by round, plus the aftermath;
* TOTAL:     watched it all, but entered only totals (per judge, per fighter) plus the aftermath;
* SIMULATED: used the game's simulate button; only the winner (or draw), the method and, for KO/TKO,
             the round are known. No stoppage time, scorecards, punches or aftermath.

The result:
* a winner by UD, SD, MD, KO or TKO, or a DRAW (no winner). Draws only come from decisions, so a draw
  has its own decision type: UD (unanimous draw), SD (split draw) or MD (majority draw);
* KO/TKO: the round it ended in (1..scheduled rounds) and, unless simulated, the stoppage time within
  the round, 0'00"00 to 3'00"00 (stored in hundredths of a second); TKO may give a reason;
* decisions go the distance: the bout reached its scheduled number of rounds.

Scorecards (10-point must system, three judges): every COMPLETED round, i.e. all rounds for a decision
and rounds 1..N-1 for a stoppage in round N. Per round each score is 0-10 and at least one fighter
scores 10. For decisions the cards must agree with the result (a card "favours" whoever has more points):
UD = all three favour the winner; SD = two favour the winner, one the loser; MD = two favour the winner,
one is even. Draws: a unanimous draw (UD) has all three cards even, a split draw (SD) one card each way
and one even, a majority draw (MD) two even and one for a fighter. Stoppages: no agreement needed (a
fighter can be behind on the cards and still win by KO).

Punch statistics: per fighter, for every round reached (stoppage round included), landed and thrown for
jab, cross, lead hook, rear hook, lead uppercut, rear uppercut, head, body and counter, plus how many
times the fighter was knocked down. Landed never exceeds thrown (per round, so also in total). The six
punch types add up to head + body, for landed and for thrown (per round, or the totals in TOTAL mode).
Knockdowns decide a scored round (SPECTATE): if one fighter went down n more times than the other in a
round, every judge must score it 10-(9-n) to the other fighter: 10-8 for one, 10-7 for two (equal numbers
cancel out). A stopped round has no scores, so it is never checked; TOTAL mode can't be checked by round.
"Knocked down" counts the times THIS fighter went down. A TKO by the 3 knockdown rule needs the loser
down at least 3 times in the final round (in total, in TOTAL mode).

Aftermath: per fighter, prize money (0-1000), fans (the fighter's NEW TOTAL fan count after the bout, not
the gain) and XP gained (both >= 0), and the change of the five
whole-bout tendencies (any whole number, default 0).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date

import re
import sqlite3

from . import champions, post_bout

RECORDING_MODES = ("SPECTATE", "TOTAL", "SIMULATED")
# The game's clock: a round shows 1:00, but at DOUBLE (the game's default) it really lasts 30 seconds.
# Recorded with SPECTATE/TOTAL results; a SIMULATED bout isn't played, so it has none (NULL).
CLOCK_SPEEDS = ("NORMAL", "DOUBLE")
DEFAULT_CLOCK_SPEED = "DOUBLE"
ROUND_SECONDS = {"NORMAL": 60, "DOUBLE": 30}           # real seconds per round at each clock speed
WIN_METHODS = ("UD", "SD", "MD", "KO", "TKO")
DRAW = "DRAW"
DECISIONS = ("UD", "SD", "MD")
STOPPAGES = ("KO", "TKO")
TKO_REASONS = ("3 knockdown rule", "referee stoppage", "doctor stoppage")
JUDGES = (1, 2, 3)
MAX_SCORE = 10
ROUND_LENGTH_CS = 3 * 60 * 100                # a round lasts 3 minutes (in hundredths of a second)

PUNCH_FIELDS = ("jab", "cross", "lead_hook", "rear_hook", "lead_uppercut", "rear_uppercut", "head", "body", "counter")
PUNCH_LABELS = {name: name.replace("_", " ").title() for name in PUNCH_FIELDS}
# Every punch is one of the six types AND lands on (or is aimed at) exactly one target, so for each fighter
# and round: jab + cross + hooks + uppercuts = head + body, for landed and for thrown. Counter is a
# property of a punch (thrown as a counter), not a type or a target, so it is in neither sum.
PUNCH_TYPES = ("jab", "cross", "lead_hook", "rear_hook", "lead_uppercut", "rear_uppercut")
PUNCH_TARGETS = ("head", "body")
AFTERMATH_TENDENCIES = ("body_head", "single_combinations", "speed_power", "inside_outside", "block_dodge")
MAX_PRIZE_MONEY = 1000


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ScoreCard:
    """One judge's scores for one round (round None = the judge's totals, TOTAL mode)."""

    judge: int
    round: int | None
    red: int
    blue: int


@dataclass(frozen=True)
class PunchStats:
    """One fighter's punches for one round (round None = totals, TOTAL mode).
    `counts[field] = (landed, thrown)` for every PUNCH_FIELDS name; `knockdowns` = times knocked down."""

    fighter_id: int
    round: int | None
    counts: dict[str, tuple[int, int]]
    knockdowns: int = 0


@dataclass(frozen=True)
class Aftermath:
    """What one fighter got out of the bout."""

    fighter_id: int
    prize_money: int = 0
    fans: int = 0                              # the fighter's total fan count after the bout (not the gain)
    xp: int = 0
    tendency_changes: dict[str, int] = field(default_factory=lambda: dict.fromkeys(AFTERMATH_TENDENCIES, 0))


@dataclass(frozen=True)
class BoutResult:
    """Everything recorded for a bout. Leave out what the mode doesn't record."""

    mode: str                                  # SPECTATE, TOTAL or SIMULATED
    winner_fighter_id: int | None              # None = decision draw
    method: str                                # UD, SD, MD, KO, TKO, or DRAW
    end_round: int | None = None               # KO/TKO only (decisions: the scheduled rounds, filled in)
    stoppage_time_cs: int | None = None        # KO/TKO, not SIMULATED: time in the round, hundredths of a second
    tko_reason: str | None = None              # TKO only, optional
    draw_type: str | None = None               # DRAW only, required: UD (unanimous), SD (split) or MD (majority)
    scorecards: tuple[ScoreCard, ...] = ()
    punches: tuple[PunchStats, ...] = ()
    aftermath: tuple[Aftermath, ...] = ()
    clock_speed: str | None = DEFAULT_CLOCK_SPEED   # NORMAL or DOUBLE; ignored (saved as none) for SIMULATED


# --------------------------------------------------------------------------- #
# Stoppage time: 0'00"00
# --------------------------------------------------------------------------- #
_TIME = re.compile(r"""^\s*(\d)'(\d{1,2})"(\d{1,2})\s*$""")


def parse_stoppage_time(text: str) -> int | None:
    """0'00"00 (minutes'seconds"hundredths) -> hundredths of a second; None if it doesn't parse."""
    match = _TIME.match(text or "")
    if not match:
        return None
    minutes, seconds, hundredths = (int(g) for g in match.groups())
    if seconds >= 60:
        return None
    return (minutes * 60 + seconds) * 100 + hundredths


def format_stoppage_time(hundredths: int) -> str:
    seconds, cs = divmod(hundredths, 100)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes}'{seconds:02d}\"{cs:02d}"


# --------------------------------------------------------------------------- #
# Scorecard verdicts
# --------------------------------------------------------------------------- #
def card_totals(scorecards: tuple[ScoreCard, ...] | list[ScoreCard]) -> dict[int, tuple[int, int]]:
    """{judge: (red total, blue total)}."""
    totals = {judge: [0, 0] for judge in JUDGES}
    for card in scorecards:
        totals[card.judge][0] += card.red
        totals[card.judge][1] += card.blue
    return {judge: (red, blue) for judge, (red, blue) in totals.items()}


def decision_from_cards(totals: dict[int, tuple[int, int]]) -> tuple[str, str | None]:
    """What three cards say: (decision, 'red'/'blue', or None for a draw).
    Wins: UD 3-0, SD 2-1, MD 2-0 with one even. Draws: UD all three even, SD 1-1 with one even,
    MD two even and one for a fighter."""
    red = sum(1 for r, b in totals.values() if r > b)
    blue = sum(1 for r, b in totals.values() if b > r)
    for side, mine, theirs in (("red", red, blue), ("blue", blue, red)):
        if mine == 3:
            return "UD", side
        if mine == 2:
            return ("SD", side) if theirs == 1 else ("MD", side)
    even = 3 - red - blue
    return {3: "UD", 1: "SD", 2: "MD"}[even], None


def describe_decision(decision: str, side: str | None) -> str:
    """'UD' + 'red' -> 'UD for the red corner'; 'SD' + None -> 'a split draw'."""
    if side is None:
        return {"UD": "a unanimous draw", "SD": "a split draw", "MD": "a majority draw"}[decision]
    return f"{decision} for the {side} corner"


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
def _bout(conn: sqlite3.Connection, bout_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT b.*, rf.last_name AS red_last_name, bf.last_name AS blue_last_name
        FROM bouts b JOIN fighters rf ON rf.fighter_id = b.red_fighter_id
                     JOIN fighters bf ON bf.fighter_id = b.blue_fighter_id
        WHERE b.bout_id = ?
        """,
        (bout_id,),
    ).fetchone()


def knockdown_score(red_down: int, blue_down: int) -> tuple[str, int, int] | None:
    """The score knockdowns force on a round: ('red' or 'blue' = who scored them, red score, blue score), or
    None if they cancel out. One net knockdown = 10-8, two = 10-7 (always 10 for the fighter who stayed up more)."""
    net = blue_down - red_down                    # > 0: blue went down more, so the round is red's
    if net == 0:
        return None
    loser_score = max(0, 9 - abs(net))
    return ("red", 10, loser_score) if net > 0 else ("blue", loser_score, 10)


def knockdown_score_errors(result: BoutResult, red_id: int, blue_id: int, red_name: str, blue_name: str) -> list[str]:
    """Every scored round whose cards don't match what its knockdowns force (see knockdown_score)."""
    errors = []
    down = {(p.fighter_id, p.round): p.knockdowns for p in result.punches}
    cards = {(c.judge, c.round): c for c in result.scorecards}
    for rnd in sorted({c.round for c in result.scorecards if c.round is not None}):
        forced = knockdown_score(down.get((red_id, rnd), 0), down.get((blue_id, rnd), 0))
        if forced is None:
            continue
        side, red_score, blue_score = forced
        wrong = [f"judge {j} has {cards[(j, rnd)].red}-{cards[(j, rnd)].blue}" for j in JUDGES
                 if (cards[(j, rnd)].red, cards[(j, rnd)].blue) != (red_score, blue_score)]
        if wrong:
            red_d, blue_d = down.get((red_id, rnd), 0), down.get((blue_id, rnd), 0)
            winner = red_name if side == "red" else blue_name
            errors.append(f"Round {rnd}: {red_name} went down {red_d} time{'s' * (red_d != 1)} and {blue_name} "
                          f"{blue_d}, so every judge must score it {max(red_score, blue_score)}-{min(red_score, blue_score)} "
                          f"to {winner} ({red_name}-{blue_name} {red_score}-{blue_score}); " + ", ".join(wrong) + ".")
    return errors


def rounds_reached(result: BoutResult, scheduled_rounds: int) -> int:
    """The last round fought: the stoppage round, or the scheduled rounds for a decision."""
    return result.end_round if result.method in STOPPAGES and result.end_round else scheduled_rounds


def result_errors(bout: sqlite3.Row, result: BoutResult) -> list[str]:
    """Every problem with a result for this bout (empty = it can be saved). `bout` needs the bouts columns."""
    errors: list[str] = []
    red_id, blue_id = bout["red_fighter_id"], bout["blue_fighter_id"]
    fighters = (red_id, blue_id)
    scheduled = bout["scheduled_rounds"]
    mode = result.mode

    # --- the result ---
    if mode not in RECORDING_MODES:
        return [f"Choose how the bout was recorded ({', '.join(RECORDING_MODES)})."]
    if mode != "SIMULATED" and result.clock_speed not in CLOCK_SPEEDS:
        errors.append(f"Choose the clock speed the bout was played at ({', '.join(CLOCK_SPEEDS)}).")
    if result.method == DRAW:
        if result.winner_fighter_id is not None:
            errors.append("A draw has no winner.")
        if result.draw_type not in DECISIONS:
            errors.append(f"A draw is a decision: choose the kind of draw ({', '.join(DECISIONS)}).")
    elif result.method in WIN_METHODS:
        if result.winner_fighter_id not in fighters:
            errors.append("Choose the winner (red or blue corner), or a draw.")
    else:
        errors.append(f"Choose the method: {', '.join(WIN_METHODS)} (or a draw).")
    stoppage = result.method in STOPPAGES
    if stoppage:
        if result.end_round is None or not 1 <= result.end_round <= scheduled:
            errors.append(f"A {result.method} needs the round it ended in, from 1 to {scheduled}.")
        if mode == "SIMULATED":
            if result.stoppage_time_cs is not None:
                errors.append("A simulated bout has no stoppage time.")
        elif result.stoppage_time_cs is None or not 0 <= result.stoppage_time_cs <= ROUND_LENGTH_CS:
            errors.append(f"Enter the stoppage time within the round, 0'00\"00 to {format_stoppage_time(ROUND_LENGTH_CS)}.")
    else:
        if result.end_round not in (None, scheduled):
            errors.append("Only a KO or TKO ends before the scheduled rounds.")
        if result.stoppage_time_cs is not None:
            errors.append("Only a KO or TKO has a stoppage time.")
    if result.draw_type is not None and result.method != DRAW:
        errors.append("Only a draw has a draw type.")
    if result.tko_reason is not None and (result.method != "TKO" or result.tko_reason not in TKO_REASONS):
        errors.append(f"A TKO reason must be one of: {', '.join(TKO_REASONS)} (and only for a TKO).")
    if errors:
        return errors                            # the rest depends on a sound result

    reached = rounds_reached(result, scheduled)
    scored_rounds = reached - 1 if stoppage else reached

    # --- SIMULATED: nothing else may be given ---
    if mode == "SIMULATED":
        if result.scorecards or result.punches or result.aftermath:
            errors.append("A simulated bout records only the result: no scorecards, punches or aftermath.")
        return errors

    # --- scorecards ---
    expected_rounds = [None] if mode == "TOTAL" else list(range(1, scored_rounds + 1))
    if scored_rounds == 0:
        expected_rounds = []                     # stopped in round 1: no completed round to score
    keys = [(c.judge, c.round) for c in result.scorecards]
    wanted = [(j, r) for j in JUDGES for r in expected_rounds]
    if sorted(keys, key=str) != sorted(wanted, key=str):
        what = "each judge's totals" if mode == "TOTAL" else f"every judge for rounds 1-{scored_rounds}"
        errors.append(f"Scorecards: give {what}" + (" (none: no round was completed)." if not wanted else "."))
    else:
        for card in result.scorecards:
            top = MAX_SCORE if card.round is not None else MAX_SCORE * scored_rounds
            where = f"Judge {card.judge}" + (f", round {card.round}" if card.round else " (totals)")
            if not (0 <= card.red <= top and 0 <= card.blue <= top):
                errors.append(f"{where}: scores must be from 0 to {top}.")
            elif card.round is not None and MAX_SCORE not in (card.red, card.blue):
                errors.append(f"{where}: one fighter must score {MAX_SCORE} (10-point must system).")
        if not errors and result.method in DECISIONS + (DRAW,):
            cards_decision, cards_side = decision_from_cards(card_totals(result.scorecards))
            winner_side = {red_id: "red", blue_id: "blue"}.get(result.winner_fighter_id)
            entered = (result.draw_type, None) if result.method == DRAW else (result.method, winner_side)
            if (cards_decision, cards_side) != entered:
                totals = card_totals(result.scorecards)
                shown = ", ".join(f"{r}-{b}" for r, b in (totals[j] for j in JUDGES))
                errors.append(f"The scorecards ({bout['red_last_name']}-{bout['blue_last_name']}: {shown}) say "
                              f"{describe_decision(cards_decision, cards_side)}, not {describe_decision(*entered)}.")

    # --- punch statistics ---
    expected = [None] if mode == "TOTAL" else list(range(1, reached + 1))
    keys = [(p.fighter_id, p.round) for p in result.punches]
    wanted = [(f, r) for f in fighters for r in expected]
    if sorted(keys, key=str) != sorted(wanted, key=str):
        what = "totals" if mode == "TOTAL" else f"rounds 1-{reached}"
        errors.append(f"Punch statistics: give both fighters' {what}.")
    else:
        for p in result.punches:
            corner = "Red" if p.fighter_id == red_id else "Blue"
            where = f"{corner} corner" + (f", round {p.round}" if p.round else " (totals)")
            if set(p.counts) != set(PUNCH_FIELDS):
                errors.append(f"{where}: every punch field must be given.")
                continue
            for name in PUNCH_FIELDS:
                landed, thrown = p.counts[name]
                if landed < 0 or thrown < 0:
                    errors.append(f"{where}: {PUNCH_LABELS[name]} can't be negative.")
                elif landed > thrown:
                    errors.append(f"{where}: {PUNCH_LABELS[name]} landed ({landed}) is more than thrown ({thrown}).")
            if p.knockdowns < 0:
                errors.append(f"{where}: knocked down can't be negative.")
            for index, kind in enumerate(("landed", "thrown")):
                by_type = sum(p.counts[name][index] for name in PUNCH_TYPES)
                by_target = sum(p.counts[name][index] for name in PUNCH_TARGETS)
                if by_type != by_target:
                    errors.append(f"{where}: punches {kind} by type ({by_type}) don't add up to head + body ({by_target}).")
        # guard: an all-zero punch grid means the bout was saved before its statistics were typed in
        if not errors and sum(p.counts["head"][1] + p.counts["body"][1] for p in result.punches) == 0:
            errors.append("Punch statistics: no punches were thrown in the whole bout. Type in the punch "
                          "statistics before saving.")
        if result.method == "TKO" and result.tko_reason == "3 knockdown rule" and not errors:
            loser = blue_id if result.winner_fighter_id == red_id else red_id
            last = [p for p in result.punches if p.fighter_id == loser and p.round in (reached, None)]
            if sum(p.knockdowns for p in last) < 3:
                errors.append("The 3 knockdown rule needs the loser knocked down at least 3 times in the final round.")

    # --- knockdowns decide the scorecards (SPECTATE: every scored round) ---
    if not errors and mode == "SPECTATE":
        errors += knockdown_score_errors(result, red_id, blue_id, bout["red_last_name"], bout["blue_last_name"])

    # --- aftermath ---
    if sorted(a.fighter_id for a in result.aftermath) != sorted(fighters):
        errors.append("Aftermath: give both fighters' prize money, fans, XP and tendency changes.")
    else:
        for a in result.aftermath:
            corner = "Red" if a.fighter_id == red_id else "Blue"
            if not 0 <= a.prize_money <= MAX_PRIZE_MONEY:
                errors.append(f"{corner} corner: prize money must be from 0 to {MAX_PRIZE_MONEY}.")
            elif a.prize_money == 0:     # guard: every fighter is paid; 0 means the aftermath wasn't typed in
                errors.append(f"{corner} corner: no prize money. Type in the aftermath before saving.")
            if a.fans < 0 or a.xp < 0:
                errors.append(f"{corner} corner: fans and XP can't be negative.")
            if set(a.tendency_changes) != set(AFTERMATH_TENDENCIES):
                errors.append(f"{corner} corner: give a change (0 if none) for each of the five tendencies.")
    return errors


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
def record_result(conn: sqlite3.Connection, bout_id: int, result: BoutResult, today: date) -> dict:
    """Validate and save a result, update both records, write the post-bout career statistics, tendencies and
    skills (api/post_bout.py), complete the bout. One transaction (the caller's). Returns the post-bout summary:
    `{career_statistics: {fighter_id: new id or skip reason}, tendencies: {...}, skills: {...}}`."""
    bout = _bout(conn, bout_id)
    if bout is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    if bout["status"] == "completed":
        raise ValueError("This bout's result is already recorded.")
    if bout["status"] not in ("evented", "meta"):
        raise ValueError("Only a bout on a card can get a result.")
    if bout["bout_date"] != today.isoformat():
        raise ValueError(f"Results can only be recorded on the day of the bout ({bout['bout_date']}); "
                         f"the in-game date is {today.isoformat()}.")
    errors = result_errors(bout, result)
    if errors:
        raise ValueError("\n".join(errors))

    real = date.today().isoformat()
    end_round = rounds_reached(result, bout["scheduled_rounds"])
    conn.execute(
        """
        INSERT INTO bout_results (bout_id, recording_mode, winner_fighter_id, method, end_round, stoppage_time_cs,
                                  tko_reason, recorded_in_game_date, recorded_real_date, draw_type, clock_speed)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (bout_id, result.mode, result.winner_fighter_id, result.method, end_round, result.stoppage_time_cs,
         result.tko_reason, today.isoformat(), real, result.draw_type,
         None if result.mode == "SIMULATED" else result.clock_speed),
    )
    conn.executemany(
        "INSERT INTO bout_scorecards (bout_id, judge, round, red_score, blue_score) VALUES (?, ?, ?, ?, ?)",
        [(bout_id, c.judge, c.round, c.red, c.blue) for c in result.scorecards],
    )
    punch_columns = [f"{name}_{kind}" for name in PUNCH_FIELDS for kind in ("landed", "thrown")]
    conn.executemany(
        f"INSERT INTO bout_punch_stats (bout_id, fighter_id, round, {', '.join(punch_columns)}, knockdowns) "
        f"VALUES (?, ?, ?, {', '.join('?' for _ in punch_columns)}, ?)",
        [(bout_id, p.fighter_id, p.round, *[v for name in PUNCH_FIELDS for v in p.counts[name]], p.knockdowns)
         for p in result.punches],
    )
    conn.executemany(
        f"INSERT INTO bout_aftermath (bout_id, fighter_id, prize_money, fans, xp, "
        f"{', '.join(t + '_change' for t in AFTERMATH_TENDENCIES)}) VALUES (?, ?, ?, ?, ?, {', '.join('?' for _ in AFTERMATH_TENDENCIES)})",
        [(bout_id, a.fighter_id, a.prize_money, a.fans, a.xp, *[a.tendency_changes[t] for t in AFTERMATH_TENDENCIES])
         for a in result.aftermath],
    )

    # The professional records (one row per fighter; created if it was deleted).
    red_id, blue_id = bout["red_fighter_id"], bout["blue_fighter_id"]
    for fighter_id in (red_id, blue_id):
        conn.execute(
            "INSERT INTO records (fighter_id, wins, ko_wins, losses, draws) VALUES (?, 0, 0, 0, 0) "
            "ON CONFLICT (fighter_id) DO NOTHING",
            (fighter_id,),
        )
    if result.method == DRAW:
        conn.execute("UPDATE records SET draws = draws + 1 WHERE fighter_id IN (?, ?)", (red_id, blue_id))
    else:
        loser = blue_id if result.winner_fighter_id == red_id else red_id
        ko = 1 if result.method in STOPPAGES else 0
        conn.execute("UPDATE records SET wins = wins + 1, ko_wins = ko_wins + ? WHERE fighter_id = ?",
                     (ko, result.winner_fighter_id))
        conn.execute("UPDATE records SET losses = losses + 1 WHERE fighter_id = ?", (loser,))
    summary = post_bout.apply_post_bout_updates(conn, bout, result, today)   # reads the belt holder at fight time,
    title = champions.crown_title_winner(conn, bout, result.winner_fighter_id, today)   # so crown only afterwards
    if title:
        summary["title"] = title
    conn.execute("UPDATE bouts SET status = 'completed' WHERE bout_id = ?", (bout_id,))
    return summary


def undo_result(conn: sqlite3.Connection, bout_id: int, today: date) -> dict:
    """Take back a saved result, on fight night only (in-game date = the bout's date), so it can be recorded again.
    Removes exactly what record_result added: the result, its scorecards, punch statistics and aftermath; the
    win/loss/draw (and KO win) on both records; the post-bout career statistics, tendencies and skills (the
    fighters' rows dated fight night); and a belt change made by this bout (the champion it replaced, or a vacant
    belt, is restored). The bout goes back to 'evented', on its card. One transaction (the caller's).
    Returns `{fighters: [red, blue], removed: {table: rows}}`."""
    bout = _bout(conn, bout_id)
    if bout is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    result = conn.execute("SELECT * FROM bout_results WHERE bout_id = ?", (bout_id,)).fetchone()
    if bout["status"] != "completed" or result is None:
        raise ValueError("This bout has no saved result to undo.")
    if bout["bout_date"] != today.isoformat():
        raise ValueError(f"A result can only be undone on fight night ({bout['bout_date']}); the in-game date is "
                         f"{today.isoformat()}. Later days may already depend on it.")
    red_id, blue_id = bout["red_fighter_id"], bout["blue_fighter_id"]
    removed: dict[str, int] = {}

    # the belt: put back whoever this bout's result replaced (or leave the belt vacant if it was)
    changes = conn.execute("SELECT * FROM belt_history WHERE bout_id = ?", (bout_id,)).fetchall()
    if changes:
        replaced = next((c["fighter_id"] for c in changes if c["event"] == "VACATED"), None)
        conn.execute("UPDATE champion SET fighter_id = ? WHERE weight_class_id = ?", (replaced, bout["weight_class_id"]))
        removed["belt_history"] = conn.execute("DELETE FROM belt_history WHERE bout_id = ?", (bout_id,)).rowcount

    # the post-bout records (written dated fight night)
    for table in ("career_statistics", "tendencies", "skills"):
        removed[table] = conn.execute(
            f"DELETE FROM {table} WHERE fighter_id IN (?, ?) AND recorded_in_game_date = ?",
            (red_id, blue_id, bout["bout_date"]),
        ).rowcount

    # the professional records
    if result["method"] == DRAW:
        conn.execute("UPDATE records SET draws = draws - 1 WHERE fighter_id IN (?, ?)", (red_id, blue_id))
    else:
        winner = result["winner_fighter_id"]
        loser = blue_id if winner == red_id else red_id
        ko = 1 if result["method"] in STOPPAGES else 0
        conn.execute("UPDATE records SET wins = wins - 1, ko_wins = ko_wins - ? WHERE fighter_id = ?", (ko, winner))
        conn.execute("UPDATE records SET losses = losses - 1 WHERE fighter_id = ?", (loser,))

    for table in ("bout_aftermath", "bout_punch_stats", "bout_scorecards", "bout_results"):
        removed[table] = conn.execute(f"DELETE FROM {table} WHERE bout_id = ?", (bout_id,)).rowcount
    conn.execute("UPDATE bouts SET status = 'evented' WHERE bout_id = ?", (bout_id,))
    return {"fighters": [red_id, blue_id], "removed": removed}


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def get_result(conn: sqlite3.Connection, bout_id: int) -> dict | None:
    """A recorded result with its scorecards, punch statistics and aftermath (lists of rows), or None."""
    row = conn.execute("SELECT * FROM bout_results WHERE bout_id = ?", (bout_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    for key, sql in (
        ("scorecards", "SELECT * FROM bout_scorecards WHERE bout_id = ? ORDER BY judge, round"),
        ("punches", "SELECT * FROM bout_punch_stats WHERE bout_id = ? ORDER BY fighter_id, round"),
        ("aftermath", "SELECT * FROM bout_aftermath WHERE bout_id = ? ORDER BY fighter_id"),
    ):
        result[key] = [dict(r) for r in conn.execute(sql, (bout_id,)).fetchall()]
    return result


def result_cards(conn: sqlite3.Connection) -> list[dict]:
    """Every card with how many of its bouts still need a result: `card_date, headline, bout_count, open_count`,
    newest first."""
    rows = conn.execute(
        """
        SELECT c.card_date, c.headline, COUNT(*) AS bout_count,
               SUM(CASE WHEN b.status != 'completed' THEN 1 ELSE 0 END) AS open_count
        FROM cards c JOIN card_bouts cb ON cb.card_id = c.card_id JOIN bouts b ON b.bout_id = cb.bout_id
        GROUP BY c.card_id ORDER BY c.card_date DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def recent_results(conn: sqlite3.Connection, fighter_id: int, limit: int = 3) -> list[dict]:
    """A fighter's last `limit` recorded results, newest first: `bout_id, bout_date, outcome` ('W', 'L' or 'D'),
    `method, draw_type, end_round, scheduled_rounds, opponent_id, opponent_name, opponent_country`. Only bouts whose result was
    recorded in the tracker count (fights from before results were recorded aren't known one by one)."""
    rows = conn.execute(
        """
        SELECT b.bout_id, b.bout_date, b.scheduled_rounds, r.method, r.draw_type, r.end_round, r.winner_fighter_id,
               o.fighter_id AS opponent_id, o.first_name || ' ' || o.last_name AS opponent_name,
               o.country AS opponent_country
        FROM bout_results r
        JOIN bouts b ON b.bout_id = r.bout_id
        JOIN fighters o ON o.fighter_id = CASE WHEN b.red_fighter_id = ? THEN b.blue_fighter_id ELSE b.red_fighter_id END
        WHERE ? IN (b.red_fighter_id, b.blue_fighter_id)
        ORDER BY b.bout_date DESC, b.bout_id DESC
        LIMIT ?
        """,
        (fighter_id, fighter_id, limit),
    ).fetchall()
    result = []
    for row in rows:
        entry = dict(row)
        winner = entry.pop("winner_fighter_id")
        entry["outcome"] = "D" if winner is None else ("W" if winner == fighter_id else "L")
        result.append(entry)
    return result

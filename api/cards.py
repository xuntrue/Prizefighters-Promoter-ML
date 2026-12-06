from __future__ import annotations
from datetime import date

import sqlite3

from . import game_calendar

CARD_CATEGORIES = ("MAIN", "COMAIN", "UNDERCARD", "PRELIMINARY")   # top of the card first
CATEGORY_RANK = {name: rank for rank, name in enumerate(CARD_CATEGORIES)}
MAX_VENUES = 5
HOME_COUNTRY = "US"

_BOUT_SELECT = """
    SELECT b.bout_id, b.status, b.bout_date, b.scheduled_rounds, b.is_championship,
           b.weight_class_id, wc.name AS weight_class,
           b.red_fighter_id, b.blue_fighter_id,
           rf.first_name || ' ' || rf.last_name AS red_name, bf.first_name || ' ' || bf.last_name AS blue_name,
           rf.last_name AS red_last_name, bf.last_name AS blue_last_name
    FROM bouts b
    JOIN weight_classes wc ON wc.weight_class_id = b.weight_class_id
    JOIN fighters rf ON rf.fighter_id = b.red_fighter_id
    JOIN fighters bf ON bf.fighter_id = b.blue_fighter_id
"""

# --------------------------------------------------------------------------- #
# What can be carded
# --------------------------------------------------------------------------- #
def list_card_dates(conn: sqlite3.Connection) -> list[dict]:
    """Dates with bouts that can still be carded (scheduled) or whose card can still be edited (evented)."""
    rows = conn.execute(
        """
        SELECT b.bout_date,
               SUM(b.status = 'scheduled') AS scheduled_count,
               EXISTS (SELECT 1 FROM cards c WHERE c.card_date = b.bout_date) AS has_card
        FROM bouts b
        WHERE b.status IN ('scheduled', 'evented')
        GROUP BY b.bout_date
        ORDER BY b.bout_date
        """
    ).fetchall()
    return [{**dict(r), "has_card": bool(r["has_card"])} for r in rows]


def scheduled_bouts_for_date(conn: sqlite3.Connection, bout_date: date) -> list[dict]:
    """The date's bouts still waiting for a card: most scheduled rounds first, then bout_id."""
    rows = conn.execute(
        _BOUT_SELECT + " WHERE b.bout_date = ? AND b.status = 'scheduled' "
        "ORDER BY b.scheduled_rounds DESC, b.bout_id",
        (bout_date.isoformat(),),
    ).fetchall()
    return [dict(r) for r in rows]


def get_card_for_date(conn: sqlite3.Connection, card_date: date) -> dict | None:
    """The saved card for a date with its bouts in running order (main event first)."""
    card = conn.execute(
        """
        SELECT c.card_id, c.card_date, c.headline, c.slogan, c.arena_id,
               a.arena_name, a.city, a.country, a.capacity
        FROM cards c JOIN arenas a ON a.arena_id = c.arena_id
        WHERE c.card_date = ?
        """,
        (card_date.isoformat(),),
    ).fetchone()
    if card is None:
        return None
    result = dict(card)
    bouts = conn.execute(
        _BOUT_SELECT.replace("SELECT b.bout_id,", "SELECT cb.category, cb.card_position, b.bout_id,")
        + " JOIN card_bouts cb ON cb.bout_id = b.bout_id WHERE cb.card_id = ? ORDER BY cb.card_position",
        (card["card_id"],),
    ).fetchall()
    result["bouts"] = [dict(b) for b in bouts]
    return result


# --------------------------------------------------------------------------- #
# Headline
# --------------------------------------------------------------------------- #
def headline_for_bout(conn: sqlite3.Connection, bout_id: int) -> str:
    """'<Red last name> vs <Blue last name>', plus 2, 3, ... when the pair has met before.

    The number is how many bouts between the two (either corner) happen on or before this
    one's date, counting this one.
    """
    row = conn.execute(_BOUT_SELECT + " WHERE b.bout_id = ?", (bout_id,)).fetchone()
    if row is None:
        raise ValueError(f"Bout #{bout_id} does not exist.")
    earlier = conn.execute(
        "SELECT COUNT(*) FROM bouts WHERE bout_id <> ? AND bout_date < ? AND "
        "((red_fighter_id = ? AND blue_fighter_id = ?) OR (red_fighter_id = ? AND blue_fighter_id = ?))",
        (bout_id, row["bout_date"], row["red_fighter_id"], row["blue_fighter_id"],
         row["blue_fighter_id"], row["red_fighter_id"]),
    ).fetchone()[0]
    number = earlier + 1
    text = f"{row['red_last_name']} vs {row['blue_last_name']}"
    return f"{text} {number}" if number > 1 else text


# --------------------------------------------------------------------------- #
# Venue options
# --------------------------------------------------------------------------- #
def _fans(conn: sqlite3.Connection, fighter_id: int) -> int:
    """Latest total_fans from career statistics; 0 for a fighter with no record yet."""
    row = conn.execute(
        "SELECT total_fans FROM career_statistics WHERE fighter_id = ? ORDER BY career_stat_id DESC LIMIT 1",
        (fighter_id,),
    ).fetchone()
    return row["total_fans"] if row else 0


def venue_options(
    conn: sqlite3.Connection, main_bout_id: int, comain_bout_id: int | None = None, keep_arena_id: int | None = None
) -> dict:
    """Up to five venues for a card, from the MAIN fighters' home countries and the fan base.

    Fan base = total_fans of every MAIN and CO-MAIN fighter combined. Only arenas that could be
    sold out (capacity <= fan base) are considered, and the ones closest to the fan base come first.
    Among the five there is, where one exists, an arena in the red corner's country, one in the
    blue corner's country and one in the US; the rest come from any country. If no arena can be
    sold out (including a fan base of 0), the five smallest arenas are offered instead.
    `keep_arena_id` adds an already-booked venue to the list if it isn't one of the options.
    """
    main = conn.execute(
        "SELECT b.red_fighter_id, b.blue_fighter_id, rf.country AS red_country, bf.country AS blue_country "
        "FROM bouts b JOIN fighters rf ON rf.fighter_id = b.red_fighter_id "
        "JOIN fighters bf ON bf.fighter_id = b.blue_fighter_id WHERE b.bout_id = ?",
        (main_bout_id,),
    ).fetchone()
    if main is None:
        raise ValueError(f"Bout #{main_bout_id} does not exist.")

    fighter_ids = [main["red_fighter_id"], main["blue_fighter_id"]]
    if comain_bout_id is not None:
        co = conn.execute(
            "SELECT red_fighter_id, blue_fighter_id FROM bouts WHERE bout_id = ?", (comain_bout_id,)
        ).fetchone()
        if co is None:
            raise ValueError(f"Bout #{comain_bout_id} does not exist.")
        fighter_ids += [co["red_fighter_id"], co["blue_fighter_id"]]
    fighter_ids = list(dict.fromkeys(fighter_ids))
    names = {
        r["fighter_id"]: f"{r['first_name']} {r['last_name']}"
        for r in conn.execute(
            f"SELECT fighter_id, first_name, last_name FROM fighters WHERE fighter_id IN ({','.join('?' * len(fighter_ids))})",
            fighter_ids,
        )
    }
    fans = [{"fighter_id": fid, "fighter_name": names[fid], "fans": _fans(conn, fid)} for fid in fighter_ids]
    total_fans = sum(f["fans"] for f in fans)

    arenas = [
        dict(r) for r in conn.execute(
            "SELECT a.arena_id, a.arena_name, a.city, a.country, c.name AS country_name, a.capacity, a.founded "
            "FROM arenas a JOIN countries c ON c.a2 = a.country"
        )
    ]
    conditions = [
        ("Red corner's country", main["red_country"]),
        ("Blue corner's country", main["blue_country"]),
        ("United States", HOME_COUNTRY),
    ]
    sellable = [a for a in arenas if a["capacity"] <= total_fans]
    if not sellable:
        mode = "smallest"
        options = sorted(arenas, key=lambda a: (a["capacity"], a["arena_id"]))[:MAX_VENUES]
        for a in options:
            a["why"] = ["Smallest arenas"]
    else:
        mode = "sellout"
        ranked = sorted(sellable, key=lambda a: (-a["capacity"], a["arena_id"]))   # closest to the fan base first
        chosen: list[dict] = []
        for _label, country in conditions:
            if any(a["country"] == country for a in chosen):
                continue
            pick = next((a for a in ranked if a["country"] == country and a not in chosen), None)
            if pick is not None:
                chosen.append(pick)
        for a in ranked:
            if len(chosen) >= MAX_VENUES:
                break
            if a not in chosen:
                chosen.append(a)
        options = sorted(chosen, key=lambda a: (-a["capacity"], a["arena_id"]))
        for a in options:
            a["why"] = [label for label, country in conditions if a["country"] == country] or ["Closest fit"]

    if keep_arena_id is not None and all(a["arena_id"] != keep_arena_id for a in options):
        current = next((a for a in arenas if a["arena_id"] == keep_arena_id), None)
        if current is not None:
            options.append({**current, "why": ["Currently booked"]})
    return {
        "total_fans": total_fans, "fans": fans, "mode": mode, "options": options,
        "red_country": main["red_country"], "blue_country": main["blue_country"],
    }


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
def save_card(
    conn: sqlite3.Connection,
    card_date: date,
    entries: list[tuple[int, str]],
    arena_id: int,
    slogan: str | None,
    today: date,
) -> int:
    """Create the card for a date, or replace it if one is already saved; returns card_id.

    `entries` is the running order, main event first: [(bout_id, category), ...]. Every bout on the
    card becomes 'evented'; bouts that were on the old card but not the new one go back to 'scheduled'.
    """
    errors: list[str] = []
    if not game_calendar.is_bout_day(card_date):
        errors.append("A card can only be held on a Saturday (of a week the game doesn't skip).")

    existing = conn.execute(
        "SELECT card_id, created_in_game_date, created_real_date FROM cards WHERE card_date = ?",
        (card_date.isoformat(),),
    ).fetchone()
    old_ids: list[int] = []
    if existing:
        old = conn.execute(
            "SELECT cb.bout_id, b.status FROM card_bouts cb JOIN bouts b ON b.bout_id = cb.bout_id WHERE cb.card_id = ?",
            (existing["card_id"],),
        ).fetchall()
        old_ids = [r["bout_id"] for r in old]
        advanced = [r["bout_id"] for r in old if r["status"] != "evented"]
        if advanced:
            errors.append(
                "This card can't be changed any more: bout(s) "
                + ", ".join(f"#{i}" for i in advanced) + " have moved past the 'evented' stage."
            )

    bout_ids = [b for b, _ in entries]
    categories = [c for _, c in entries]
    if not entries:
        errors.append("The card has no bouts.")
    if len(set(bout_ids)) != len(bout_ids):
        errors.append("A bout can only be on the card once.")
    bad = sorted({c for c in categories if c not in CATEGORY_RANK})
    if bad:
        errors.append(f"Unknown category: {', '.join(bad)}.")
    else:
        if categories.count("MAIN") != 1:
            errors.append("A card needs exactly one MAIN bout.")
        if categories.count("COMAIN") > 1:
            errors.append("A card can have at most one COMAIN bout.")
        ranks = [CATEGORY_RANK[c] for c in categories]
        if ranks != sorted(ranks):
            errors.append("The bouts must be ordered MAIN, COMAIN, UNDERCARD, then PRELIMINARY.")

    for bout_id in dict.fromkeys(bout_ids):
        bout = conn.execute("SELECT bout_date, status FROM bouts WHERE bout_id = ?", (bout_id,)).fetchone()
        if bout is None:
            errors.append(f"Bout #{bout_id} does not exist.")
        elif bout["bout_date"] != card_date.isoformat():
            errors.append(f"Bout #{bout_id} is on {bout['bout_date']}, not {card_date.isoformat()}.")
        elif not (bout["status"] == "scheduled" or (bout["status"] == "evented" and bout_id in old_ids)):
            errors.append(f"Bout #{bout_id} is '{bout['status']}' and can't be added to this card.")

    if conn.execute("SELECT 1 FROM arenas WHERE arena_id = ?", (arena_id,)).fetchone() is None:
        errors.append("Choose a venue for the card.")
    if errors:
        raise ValueError("\n".join(errors))

    main_id = bout_ids[categories.index("MAIN")]
    headline = headline_for_bout(conn, main_id)
    slogan = (slogan or "").strip() or None

    if existing:
        card_id = existing["card_id"]
        conn.execute("DELETE FROM card_bouts WHERE card_id = ?", (card_id,))
        conn.executemany("UPDATE bouts SET status = 'scheduled' WHERE bout_id = ?", [(i,) for i in old_ids])
        conn.execute(
            "UPDATE cards SET headline = ?, slogan = ?, arena_id = ? WHERE card_id = ?",
            (headline, slogan, arena_id, card_id),
        )
    else:
        card_id = conn.execute(
            "INSERT INTO cards (card_date, headline, slogan, arena_id, created_in_game_date, created_real_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (card_date.isoformat(), headline, slogan, arena_id, today.isoformat(), date.today().isoformat()),
        ).lastrowid
    for position, (bout_id, category) in enumerate(entries, start=1):
        conn.execute(
            "INSERT INTO card_bouts (card_id, bout_id, category, card_position) VALUES (?, ?, ?, ?)",
            (card_id, bout_id, category, position),
        )
        conn.execute("UPDATE bouts SET status = 'evented' WHERE bout_id = ?", (bout_id,))
    return card_id


def delete_card(conn: sqlite3.Connection, card_id: int) -> None:
    """Disband a card: its bouts go back to 'scheduled'. Not allowed once any bout has moved on."""
    if conn.execute("SELECT 1 FROM cards WHERE card_id = ?", (card_id,)).fetchone() is None:
        raise ValueError(f"Card #{card_id} does not exist.")
    rows = conn.execute(
        "SELECT cb.bout_id, b.status FROM card_bouts cb JOIN bouts b ON b.bout_id = cb.bout_id WHERE cb.card_id = ?",
        (card_id,),
    ).fetchall()
    advanced = [r["bout_id"] for r in rows if r["status"] != "evented"]
    if advanced:
        raise ValueError(
            "This card can't be deleted: bout(s) " + ", ".join(f"#{i}" for i in advanced)
            + " have moved past the 'evented' stage."
        )
    conn.executemany("UPDATE bouts SET status = 'scheduled' WHERE bout_id = ?", [(r["bout_id"],) for r in rows])
    conn.execute("DELETE FROM cards WHERE card_id = ?", (card_id,))   # its card_bouts rows go with it
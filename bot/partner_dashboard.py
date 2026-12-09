"""Read-only purchase history and actual commissions; never reconstruct historical income."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from bot import db as db_backend

REPORT_TIMEZONE = ZoneInfo("Europe/Moscow")
PAGE_SIZE = 20
PERIOD_DAYS = {"today": 1, "week": 7, "month": 30, "all": None}
DETAILS = {"team", "payments", "repeats", "withdrawals"}


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _number(value):
    return float(_money(value))


def _iso(value, source_zone):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=source_zone)
    return stamp.astimezone(UTC).isoformat()


def _empty_line():
    return {"payments": 0, "turnover_rub": Decimal(0), "commission_rub": Decimal(0)}


def _serialize_period(lines, repeats):
    return {
        "level1": {key: float(value) if isinstance(value, Decimal) else value
                   for key, value in lines[1].items()},
        "level2": {key: float(value) if isinstance(value, Decimal) else value
                   for key, value in lines[2].items()},
        "turnover_rub": float(sum(line["turnover_rub"] for line in lines.values())),
        "commission_rub": float(sum(line["commission_rub"] for line in lines.values())),
        "repeat_rub": float(repeats),
        "income_rub": float(sum(line["commission_rub"] for line in lines.values()) + repeats),
    }


def _normalize_query(detail, level, offset, search, period):
    return (
        detail if isinstance(detail, str) and detail in DETAILS else "team",
        level if type(level) is int and level in (1, 2) else 1,
        min(100000, max(0, offset)) if type(offset) is int else 0,
        search.strip()[:80] if isinstance(search, str) else "",
        period if isinstance(period, str) and period in PERIOD_DAYS else "all",
    )


def _search_pattern(value: str) -> str:
    value = value.removeprefix("@").lower()
    return "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


async def _rows(db, sql, params=()):
    return await (await db.execute(sql, params)).fetchall()


async def _one(db, sql, params=()):
    return await (await db.execute(sql, params)).fetchone()


async def get_partner_dashboard(user_id: int, *, detail="team", level=1, offset=0,
                                search="", period="all", now=None):
    """Only call with the internal ID of an authenticated actor.

    Recorded commissions use credit dates; unrecorded purchases use invoice dates.
    Current team membership is distinct from historical ledger attribution.
    The existing user balance remains authoritative for withdrawals.
    """
    detail, level, offset, search, period = _normalize_query(
        detail, level, offset, search, period
    )
    today = (now or datetime.now(UTC)).astimezone(REPORT_TIMEZONE).date()
    starts = {key: (today - timedelta(days=days - 1)).isoformat() if days else None
              for key, days in PERIOD_DAYS.items()}
    daily = {}
    # Ledger rows prove historical attribution even after a team changes.
    # Otherwise require both current edges AND dated referral records before
    # the invoice; never expose an old purchase to a newly assigned partner.
    # A recorded commission for a different partner on that line is conflicting
    # evidence, not permission to guess historical attribution.
    history = """
        WITH historical_team AS (
            SELECT u.id AS member_id, 1 AS level, r.created_at AS joined_at,
                   r.created_at AS upstream_at
            FROM users u JOIN referrals r
              ON r.referred_id = u.id AND r.referrer_id = u.referred_by
            WHERE u.referred_by = ?
            UNION ALL
            SELECT child.id AS member_id, 2 AS level, r.created_at AS joined_at,
                   upstream.created_at AS upstream_at
            FROM users child JOIN users parent ON child.referred_by = parent.id
            JOIN referrals r ON r.referred_id = child.id AND r.referrer_id = parent.id
            JOIN referrals upstream
              ON upstream.referred_id = parent.id AND upstream.referrer_id = parent.referred_by
            WHERE parent.referred_by = ?
        ), purchase_history AS (
            SELECT pc.transaction_id, pc.referred_id, pc.level,
                   pc.created_at, t.created_at AS invoice_at,
                   t.amount_rub AS base_amount_rub,
                   pc.base_amount_rub AS recorded_base_rub, pc.percent,
                   pc.amount_rub, 1 AS commission_recorded
            FROM partner_commissions pc
            JOIN transactions t ON t.id = pc.transaction_id AND t.status = 'completed'
            WHERE pc.referrer_id = ?
            UNION ALL
            SELECT t.id, team.member_id, team.level, t.created_at, t.created_at,
                   t.amount_rub, 0, NULL, NULL, 0
            FROM historical_team team
            JOIN transactions t ON t.user_id = team.member_id AND t.status = 'completed'
            WHERE datetime(t.created_at) >= datetime(team.joined_at)
              AND datetime(t.created_at) >= datetime(team.upstream_at)
              AND NOT EXISTS (
                  SELECT 1 FROM partner_commissions pc
                  WHERE pc.transaction_id = t.id
                    AND (pc.level = team.level OR pc.referrer_id = ?)
              )
        )
    """
    history_args = (user_id, user_id, user_id, user_id)
    async with db_backend.connect() as db:
        db.row_factory = db_backend.Row
        postgres = db_backend.is_postgres()
        if postgres:
            # Start the snapshot before any query, even if connection setup opened a transaction.
            await db.rollback()
            await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            await db.execute("BEGIN")
        try:
            source_zone = (ZoneInfo(str((await _one(db, "SHOW timezone"))[0]))
                           if postgres else UTC)

            def report_day(column):
                # column names below are fixed by the server, never request input.
                if postgres:
                    return (f"CAST(CAST(({column} AT TIME ZONE current_setting(\'TimeZone\')) "
                            "AT TIME ZONE \'Europe/Moscow\' AS DATE) AS TEXT)")
                return f"CAST(date(CAST({column} AS TEXT), \'+3 hours\') AS TEXT)"

            account = await _one(db, """
                SELECT u.partner_balance_rub, u.partner_total_revenue_rub,
                       u.partner_withdrawn_rub, u.prompt_repeat_total_rub,
                       COALESCE((SELECT SUM(w.amount_rub) FROM partner_withdrawals w
                                 WHERE w.user_id = u.id AND w.status = 'requested'), 0) AS pending
                FROM users u WHERE u.id = ?
            """, (user_id,))
            if account is None:
                raise PermissionError("Partner account not found")
            # PostgreSQL timestamps are naive local session timestamps (production
            # currently Europe/London); SQLite CURRENT_TIMESTAMP is UTC.
            commission_rows = await _rows(db, history + f"""
                SELECT {report_day("created_at")} AS day,
                       level, COUNT(*) AS payments,
                       SUM(base_amount_rub) AS turnover, SUM(amount_rub) AS commission,
                       SUM(recorded_base_rub) AS recorded_turnover,
                       SUM(CASE WHEN commission_recorded = 0 THEN 1 ELSE 0 END) AS unrecorded
                FROM purchase_history GROUP BY 1, 2
            """, history_args)
            repeat_rows = await _rows(db, f"""
                SELECT {report_day("created_at")} AS day,
                       COUNT(*) AS events, SUM(amount_rub) AS amount
                FROM prompt_repeat_events WHERE author_id = ? GROUP BY 1
            """, (user_id,))
            periods = {key: {1: _empty_line(), 2: _empty_line()} for key in PERIOD_DAYS}
            repeats = {key: Decimal(0) for key in PERIOD_DAYS}
            repeat_counts = dict.fromkeys(PERIOD_DAYS, 0)

            def day_bucket(day):
                return daily.setdefault(day, {"day": day, "level1_rub": Decimal(0),
                                               "level2_rub": Decimal(0), "repeat_rub": Decimal(0)})

            def applicable(day, key):
                return key == "all" or (day and starts[key] <= day <= today.isoformat())

            recorded_turnover = Decimal(0)
            unrecorded_counts = {1: 0, 2: 0}
            for row in commission_rows:
                recorded_turnover += _money(row["recorded_turnover"])
                unrecorded_counts[int(row["level"])] += int(row["unrecorded"])
                day = row["day"]
                line = int(row["level"])
                amount = _money(row["commission"])
                for key in PERIOD_DAYS:
                    if applicable(day, key):
                        target = periods[key][line]
                        target["payments"] += int(row["payments"])
                        target["turnover_rub"] += _money(row["turnover"])
                        target["commission_rub"] += amount
                if day and starts["month"] <= day <= today.isoformat():
                    day_bucket(day)[f"level{line}_rub"] += amount
            for row in repeat_rows:
                day = row["day"]
                amount = _money(row["amount"])
                for key in PERIOD_DAYS:
                    if applicable(day, key):
                        repeats[key] += amount
                        repeat_counts[key] += int(row["events"])
                if day and starts["month"] <= day <= today.isoformat():
                    day_bucket(day)["repeat_rub"] += amount

            payment_counts = await _one(db, history + f"""
                SELECT COUNT(DISTINCT transaction_id) AS lifetime,
                       COUNT(DISTINCT CASE WHEN {report_day("created_at")} BETWEEN ? AND ? THEN transaction_id END) AS today,
                       COUNT(DISTINCT CASE WHEN {report_day("created_at")} BETWEEN ? AND ? THEN transaction_id END) AS week,
                       COUNT(DISTINCT CASE WHEN {report_day("created_at")} BETWEEN ? AND ? THEN transaction_id END) AS month
                FROM purchase_history
            """, (*history_args, starts["today"], today.isoformat(), starts["week"], today.isoformat(),
                  starts["month"], today.isoformat()))
            summary = {key: {
                **_serialize_period(lines, repeats[key]),
                "purchase_count": int(payment_counts["lifetime" if key == "all" else key]),
                "repeat_count": repeat_counts[key],
            } for key, lines in periods.items()}
            for i in range(30):
                day_bucket((today - timedelta(days=i)).isoformat())
            chart = [{key: float(value) if isinstance(value, Decimal) else value
                      for key, value in daily[day].items()} for day in sorted(daily)]

            counts = await _one(db, """
                SELECT (SELECT COUNT(*) FROM users WHERE referred_by = ?) AS level1,
                       (SELECT COUNT(*) FROM users child JOIN users parent ON child.referred_by = parent.id
                        WHERE parent.referred_by = ?) AS level2
            """, (user_id, user_id))
            # Count only evidence gaps for the current direct attachment.
            # A missing row does NOT establish who received the money.
            gap = await _one(db, """
                SELECT COUNT(*) AS payments, COALESCE(SUM(t.amount_rub), 0) AS turnover,
                       MIN(t.created_at) AS first_at, MAX(t.created_at) AS last_at
                FROM referrals r JOIN users u ON u.id = r.referred_id AND u.referred_by = r.referrer_id
                JOIN transactions t ON t.user_id = u.id AND t.status = 'completed'
                WHERE r.referrer_id = ? AND datetime(t.created_at) >= datetime(r.created_at)
                  AND NOT EXISTS (
                      SELECT 1 FROM partner_commissions pc
                      WHERE pc.transaction_id = t.id AND pc.referrer_id = r.referrer_id AND pc.level = 1
                  )
            """, (user_id,))
            rows = []
            if detail == "team":
                # Never expose telegram IDs, email, phone or payment credentials.
                rows = await _rows(db, history + """,
                    team AS (
                        SELECT u.id, u.username, u.first_name, u.referred_by,
                               1 AS level
                        FROM users u WHERE u.referred_by = ?
                        UNION ALL
                        SELECT u.id, u.username, u.first_name, u.referred_by,
                               2 AS level
                        FROM users u JOIN users parent ON u.referred_by = parent.id
                        WHERE parent.referred_by = ?
                    ), page AS (
                        SELECT * FROM team WHERE level = ?
                          AND (LOWER(COALESCE(username, '')) LIKE ? ESCAPE '!'
                               OR LOWER(COALESCE(first_name, '')) LIKE ? ESCAPE '!'
                               OR CAST(id AS TEXT) LIKE ? ESCAPE '!')
                        ORDER BY id DESC LIMIT ? OFFSET ?
                    )
                    SELECT p.id, p.username, p.first_name,
                           (SELECT MIN(r.created_at) FROM referrals r
                            WHERE r.referred_id = p.id AND r.referrer_id = p.referred_by) AS joined_at,
                           COUNT(ph.transaction_id) AS purchases,
                           COALESCE(SUM(ph.base_amount_rub), 0) AS turnover,
                           COALESCE(SUM(ph.amount_rub), 0) AS commission,
                           SUM(CASE WHEN ph.commission_recorded = 0 THEN 1 ELSE 0 END) AS unrecorded
                    FROM page p
                    LEFT JOIN purchase_history ph ON ph.referred_id = p.id AND ph.level = p.level
                    GROUP BY p.id, p.username, p.first_name, p.referred_by
                    ORDER BY p.id DESC
                """, (*history_args, user_id, user_id, level, _search_pattern(search),
                      _search_pattern(search), _search_pattern(search), PAGE_SIZE + 1, offset))
                entries = [{
                    "id": str(row["id"]), "name": row["first_name"] or f'Участник #{row["id"]}',
                    "username": row["username"] or None,
                    "joined_at": _iso(row["joined_at"], source_zone), "payments": int(row["purchases"]),
                    "turnover_rub": _number(row["turnover"]), "commission_rub": _number(row["commission"]),
                    "unrecorded_payments": int(row["unrecorded"]),
                } for row in rows[:PAGE_SIZE]]
            elif detail == "payments":
                rows = await _rows(db, history + f"""
                    SELECT ph.*, u.first_name, u.username
                    FROM purchase_history ph
                    JOIN users u ON u.id = ph.referred_id
                    WHERE ph.level = ?
                      AND (? = 'all' OR {report_day("ph.created_at")}
                           BETWEEN ? AND ?)
                    ORDER BY ph.created_at DESC, ph.transaction_id DESC LIMIT ? OFFSET ?
                """, (*history_args, level, period, starts[period] or "", today.isoformat(),
                      PAGE_SIZE + 1, offset))
                entries = [{
                    "id": str(row["transaction_id"]), "member_id": str(row["referred_id"]),
                    "name": row["first_name"] or f'Участник #{row["referred_id"]}',
                    "username": row["username"] or None,
                    "created_at": _iso(row["created_at"], source_zone),
                    "invoice_at": _iso(row["invoice_at"], source_zone),
                    "turnover_rub": _number(row["base_amount_rub"]),
                    "commission_recorded": bool(row["commission_recorded"]),
                    "percent": float(row["percent"]) if row["percent"] is not None else None,
                    "commission_rub": _number(row["amount_rub"]) if row["amount_rub"] is not None else None,
                    "level": int(row["level"]),
                } for row in rows[:PAGE_SIZE]]
            elif detail == "repeats":
                rows = await _rows(db, f"""
                    SELECT e.id, e.created_at, e.amount_rub, e.credits_spent,
                           e.source_type, u.first_name, u.username
                    FROM prompt_repeat_events e
                    LEFT JOIN users u ON u.id = e.repeater_id
                    WHERE e.author_id = ?
                      AND (? = 'all' OR {report_day("e.created_at")} BETWEEN ? AND ?)
                    ORDER BY e.created_at DESC, e.id DESC LIMIT ? OFFSET ?
                """, (user_id, period, starts[period] or "", today.isoformat(), PAGE_SIZE + 1, offset))
                entries = [{
                    "id": str(row["id"]), "name": row["first_name"] or "Пользователь",
                    "username": row["username"] or None,
                    "created_at": _iso(row["created_at"], source_zone),
                    "amount_rub": _number(row["amount_rub"]),
                    "credits_spent": float(row["credits_spent"]) if row["credits_spent"] is not None else None,
                    "source_type": row["source_type"],
                } for row in rows[:PAGE_SIZE]]
            else:
                rows = await _rows(db, """
                    SELECT id, amount_rub, status, created_at, updated_at
                    FROM partner_withdrawals WHERE user_id = ?
                    ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
                """, (user_id, PAGE_SIZE + 1, offset))
                entries = [{
                    "id": str(row["id"]), "amount_rub": _number(row["amount_rub"]),
                    "status": row["status"], "created_at": _iso(row["created_at"], source_zone),
                    "updated_at": _iso(row["updated_at"], source_zone),
                } for row in rows[:PAGE_SIZE]]

            raw = _money(account["partner_balance_rub"])
            pending = _money(account["pending"])
            account_turnover = _money(account["partner_total_revenue_rub"])
            recorded_repeats = repeats["all"]
            account_repeats = _money(account["prompt_repeat_total_rub"])
            # Lifetime counters can include legacy paths lacking a ledger row.
            # Do not backfill by multiplying old turnover by the current rate.
            totals_match = recorded_turnover == account_turnover and recorded_repeats == account_repeats
            coverage_complete = totals_match and int(gap["payments"]) == 0 and not any(unrecorded_counts.values())
            return {
                "timezone": str(REPORT_TIMEZONE), "source_timezone": str(source_zone), "as_of": today.isoformat(),
                "periods": summary, "chart": chart,
                "team_counts": {"level1": int(counts["level1"]), "level2": int(counts["level2"])},
                "available_rub": float(max(Decimal(0), raw - pending)),
                "balance_rub": float(raw), "pending_rub": float(pending),
                "withdrawn_rub": _number(account["partner_withdrawn_rub"]),
                "recorded_turnover_rub": float(recorded_turnover),
                "account_turnover_rub": float(account_turnover),
                "account_repeat_total_rub": float(account_repeats),
                "ledger_totals_match": totals_match,
                "history_coverage": {
                    "status": "matched" if coverage_complete else "incomplete",
                    "unmatched_direct_payments": int(gap["payments"]),
                    "unrecorded_payments": {"level1": unrecorded_counts[1], "level2": unrecorded_counts[2]},
                    "unmatched_direct_turnover_rub": _number(gap["turnover"]),
                    "first_invoice_at": _iso(gap["first_at"], source_zone),
                    "last_invoice_at": _iso(gap["last_at"], source_zone),
                    "turnover_counter_delta_rub": float(account_turnover - recorded_turnover),
                    "repeat_counter_delta_rub": float(account_repeats - recorded_repeats),
                },
                "detail": detail, "level": level, "offset": offset,
                "next_offset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
                "entries": entries,
            }
        finally:
            await db.rollback()

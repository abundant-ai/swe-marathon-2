"""A second reader of the 64 attributes, written from M1 (the attribute index), C1 and C2 of
model-2019.md and from file-format.md, without the reference engine's code.

Which trades and records each attribute counts is a reading of its one-line description; every
such choice is a parameter (`choices`, keyed as the engine's RULES and STATED are keyed), so the
same reader can be held against the engine's choices, whatever they are. Dates are datetime.date values and
percentages are exact fractions, unlike the engine's integer arithmetic.
"""

from __future__ import annotations

import calendar
import datetime
from fractions import Fraction

LEVEL = {
    "0": 0,
    "E": 0,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
    "6": 6,
    "G": 7,
    "H": 7,
    "J": 7,
    "K": 7,
    "L": 7,
}


def day(text):
    return None if text is None else datetime.date.fromisoformat(text)


def months_back(d: datetime.date, n: int) -> datetime.date:
    """C1: the date n calendar months before d, its day clamped to the end of that month."""
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    return datetime.date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def month_number(d: datetime.date) -> int:
    return d.year * 12 + d.month - 1


def pct(num: int, den: int) -> int:
    """C2: the exact ratio as a whole percent, rounded half up."""
    return int((Fraction(100 * num, den) + Fraction(1, 2)).__floor__())


class Reader:
    def __init__(self, choices: dict):
        self.c = choices

    # --- C1 ---------------------------------------------------------------------------------

    def in_last(self, x, ref, n):
        if x is None:
            return False
        start = months_back(ref, n)
        return x >= start if self.c["window_inclusive"] else x > start

    @staticmethod
    def age(x, ref):
        n = max(0, (ref.year - x.year) * 12 + ref.month - x.month)
        while n > 0 and x > months_back(ref, n):
            n -= 1
        while x <= months_back(ref, n + 1):
            n += 1
        return n

    def average(self, total, n):
        if self.c["average_rounding"] == "down":
            return total // n
        return int((Fraction(total, n) + Fraction(1, 2)).__floor__())

    # --- one trade --------------------------------------------------------------------------

    def trade(self, t, ref):
        c = self.c
        x = dict(t)
        x["opened"] = day(t["date_opened"])
        x["reported"] = day(t["date_reported"])
        x["own"] = t["ecoa"] not in c["not_own_ecoa"]
        x["au"] = t["ecoa"] == "3"
        x["terminated"] = t["ecoa"] == "T"
        x["closed"] = bool(t.get("date_closed")) or (
            c["status_closes_trade"] and t["account_status"] in c["closed_statuses"]
        )
        x["terminal"] = t["account_status"] in c["terminal_statuses"]
        stale = c["stale_months"]
        x["recent"] = stale is None or self.in_last(x["reported"], ref, stale)
        x["open"] = not x["closed"] and not x["terminal"] and x["recent"]
        x["rev"] = t["portfolio_type"] in c["revolving_portfolios"]
        x["card"] = (
            t["account_type"] in c["bankcard_account_types"]
            and t["creditor_type"] in c["bankcard_creditors"]
        )
        x["inst"] = t["portfolio_type"] in c["installment_portfolios"]
        x["mort"] = t["portfolio_type"] in c["mortgage_portfolios"]
        x["auto"] = t["account_type"] in c["auto_account_types"]
        x["student"] = t["account_type"] in c["student_account_types"]
        x["retail"] = t["creditor_type"] in c["retail_creditors"]
        x["disputed"] = t.get("compliance_condition") in c["disputed_codes"]
        lim, high = t.get("credit_limit"), t.get("highest_credit")
        x["base"] = lim if lim else (high if high else None)
        x["bal"] = t.get("balance") or 0
        x["pd"] = t.get("amount_past_due") or 0
        pay = t.get("scheduled_payment") or 0
        if pay == 0 and x["rev"] and x["bal"] > 0 and c["payment_imputed_percent"]:
            pay = pct(x["bal"] * c["payment_imputed_percent"], 100)
        x["pay"] = pay
        x["prof"] = t.get("payment_profile") or ""
        x["rep_month"] = month_number(x["reported"])
        return x

    @staticmethod
    def months_with(x, chars, since=None):
        """Calendar months (numbers) of the profile positions holding one of `chars`, most recent
        first, from the month `since` on when it is given."""
        out = []
        for k, ch in enumerate(x["prof"]):
            m = x["rep_month"] - k
            if since is not None and m < since:
                break
            if ch in chars:
                out.append(m)
        return out

    @staticmethod
    def util_of(trades):
        with_base = [x for x in trades if x["base"] is not None]
        den = sum(x["base"] for x in with_base)
        return pct(sum(x["bal"] for x in with_base), den) if den else None

    def inquiries(self, inqs, ref, months, kinds=None, shopping=True):
        c = self.c
        n = 0
        first: dict = {}
        for d, kind in inqs:
            if kind in c["inquiry_ignored_subscribers"]:
                continue
            if kinds is not None and kind not in kinds:
                continue
            if months is not None and not self.in_last(d, ref, months):
                continue
            window = c["inquiry_shopping_days"]
            if shopping and window and kind in c["inquiry_shopping_subscribers"]:
                if kind in first and (d - first[kind]).days <= window:
                    continue
                first[kind] = d
            n += 1
        return n

    # --- the 64 attributes ------------------------------------------------------------------

    def attributes(self, app: dict) -> dict:
        c = self.c
        ref = day(app[c["reference_date"]])
        refm = month_number(ref)
        b = app["bureau"]
        trades = [self.trade(t, ref) for t in b.get("trades", [])]
        own = [x for x in trades if x["own"]]
        opn = [x for x in own if x["open"]]
        dq = [
            x
            for x in own
            if not (x["disputed"] and c["disputed_left_out_of_delinquency"])
        ]
        v: dict = {}

        def ages(pool):
            return [self.age(x["opened"], ref) for x in pool]

        v["AT01"] = len(own)
        v["AT02"] = len(opn)
        v["AT03"] = len([x for x in own if self.in_last(x["opened"], ref, 6)])
        v["AT04"] = len([x for x in own if self.in_last(x["opened"], ref, 12)])
        oldest = [
            x
            for x in trades
            if not x["terminated"]
            and (x["own"] or x["au"])
            and (not x["au"] or c["oldest_counts_authorised_user"])
        ]
        newest = [
            x
            for x in trades
            if not x["terminated"]
            and (x["own"] or x["au"])
            and (not x["au"] or c["newest_counts_authorised_user"])
        ]
        v["AT05"] = max(ages(oldest)) if oldest else None
        v["AT06"] = min(ages(newest)) if newest else None
        v["AT07"] = self.average(sum(ages(opn)), len(opn)) if opn else None
        v["AT08"] = len(
            [
                x
                for x in own
                if x["account_status"] in ("11", "13")
                and (x["pd"] == 0 or not c["satisfactory_needs_no_past_due"])
            ]
        )
        pool = own if c["never_delinquent_pool"] == "own" else opn
        if pool:
            clean = [
                x
                for x in pool
                if not any(ch in c["profile_30"] for ch in x["prof"])
                and x["account_status"] not in c["past_due_statuses"]
                and not x["terminal"]
                and x.get("payment_rating") in (None, "0")
            ]
            v["AT09"] = pct(len(clean), len(pool))
        else:
            v["AT09"] = None
        v["AT10"] = len([x for x in opn if x["inst"]])
        v["AT11"] = len([x for x in opn if x["mort"]])
        v["AT12"] = len([x for x in own if x["closed"]])

        cards = [x for x in own if x["card"]]
        ocards = [x for x in cards if x["open"]]
        v["BC01"] = len(ocards)
        v["BC02"] = len([x for x in cards if self.in_last(x["opened"], ref, 24)])
        v["BC03"] = sum(x["bal"] for x in ocards)
        key = "base" if c["bankcard_limit_uses_base"] else "credit_limit"
        v["BC04"] = sum(x.get(key) or 0 for x in ocards)
        v["BC05"] = self.util_of(ocards)
        cu = [pct(x["bal"], x["base"]) for x in ocards if x["base"] is not None]
        v["BC06"] = max(cu) if cu else None
        hi = c["bankcard_high_util"]
        v["BC07"] = len(
            [
                u
                for u in cu
                if (u >= hi if c["bankcard_high_util_inclusive"] else u > hi)
            ]
        )
        v["BC08"] = min(ages(cards)) if cards else None
        owing = [x for x in ocards if x["bal"] > 0]
        v["BC09"] = len(owing)
        v["BC10"] = (
            self.average(sum(x["bal"] for x in owing), len(owing)) if owing else None
        )

        revs = [x for x in opn if x["rev"]]
        v["RV01"] = len(revs)
        v["RV02"] = sum(x["bal"] for x in revs)
        v["RV03"] = self.util_of(revs)
        v["RV04"] = len([x for x in revs if x["bal"] > 0])
        v["RV05"] = len([x for x in opn if x["retail"]])
        hi = c["revolving_high_util"]
        ru = [pct(x["bal"], x["base"]) for x in revs if x["base"] is not None]
        v["RV06"] = len(
            [
                u
                for u in ru
                if (u >= hi if c["revolving_high_util_inclusive"] else u > hi)
            ]
        )

        inst = [x for x in opn if x["inst"]]
        v["IN01"] = sum(x["bal"] for x in inst)
        amounts = sum(x.get("highest_credit") or 0 for x in inst)
        v["IN02"] = (
            pct(sum(x["bal"] for x in inst if x.get("highest_credit")), amounts)
            if amounts
            else None
        )
        v["IN03"] = sum(x["pay"] for x in opn)
        v["IN04"] = len([x for x in opn if x["auto"]])
        v["IN05"] = len([x for x in opn if x["student"]])
        own_inst = [x for x in own if x["inst"]]
        v["IN06"] = min(ages(own_inst)) if own_inst else None

        m12 = month_number(months_back(ref, 12))
        m24 = month_number(months_back(ref, 24))
        mode = c["current_past_due_from"]
        if mode == "status":
            v["DL01"] = len(
                [x for x in dq if x["account_status"] in c["past_due_statuses"]]
            )
        elif mode == "profile":
            v["DL01"] = len(
                [
                    x
                    for x in dq
                    if x["prof"][:1]
                    and x["prof"][0] in c["profile_30"]
                    and not x["closed"]
                    and not x["terminal"]
                ]
            )
        else:
            v["DL01"] = len([x for x in dq if x["pd"] > 0 and not x["terminal"]])
        v["DL02"] = len([x for x in dq if self.months_with(x, c["profile_30"], m12)])
        v["DL03"] = len([x for x in dq if self.months_with(x, c["profile_60"], m24)])
        v["DL04"] = len(
            [
                x
                for x in dq
                if self.months_with(x, c["profile_90"])
                or (
                    c["ever90_uses_status"]
                    and (
                        x["account_status"] in c["serious_statuses"]
                        or (x.get("payment_rating") or "") in c["serious_ratings"]
                    )
                )
            ]
        )
        last30 = [
            self.months_with(x, c["profile_30"])[0]
            for x in dq
            if self.months_with(x, c["profile_30"])
        ]
        v["DL05"] = refm - max(last30) if last30 else None
        last90 = [
            self.months_with(x, c["profile_90"])[0]
            for x in dq
            if self.months_with(x, c["profile_90"])
        ]
        v["DL06"] = refm - max(last90) if last90 else None
        # positions are read from the newest back and stop at the first one before the window
        levels = []
        for x in dq:
            for k, ch in enumerate(x["prof"]):
                if x["rep_month"] - k < m24:
                    break
                if ch in LEVEL:
                    levels.append(LEVEL[ch])
        v["DL07"] = max(levels) if levels else None
        v["DL08"] = sum(
            x["pd"] for x in own if not (x["terminal"] and c["past_due_skips_terminal"])
        )
        since = (
            month_number(months_back(ref, c["major_profile_months"]))
            if c["major_profile_months"]
            else None
        )
        v["DL09"] = len(
            [
                x
                for x in dq
                if x["account_status"] in c["major_statuses"]
                or (x.get("payment_rating") or "") in c["major_ratings"]
                or self.months_with(x, c["profile_major"], since)
            ]
        )
        v["DL10"] = sum(len(self.months_with(x, "1", m24)) for x in dq)
        v["DL11"] = (
            pct(
                len([x for x in opn if x["account_status"] == "11" and x["pd"] == 0]),
                len(opn),
            )
            if opn
            else None
        )

        counted, unpaid_total = [], 0
        for col in b.get("collections", []):
            unpaid = col["status"] == "unpaid"
            big = col["original_amount"] >= c["collection_min_original"]
            if unpaid and (big or not c["unpaid_balance_applies_minimum"]):
                unpaid_total += col["balance"]
            if (unpaid or c["collection_counts_paid"]) and big:
                counted.append(day(col[c["collection_anchor"]]))
        v["CO01"] = len(counted)
        v["CO02"] = len([d for d in counted if self.in_last(d, ref, 24)])
        v["CO03"] = unpaid_total
        v["CO04"] = min(self.age(d, ref) for d in counted) if counted else None

        filings = []
        for bk in b.get("bankruptcies", []):
            if bk.get("dismissed") and not c["bankruptcy_counts_dismissed"]:
                continue
            when = bk["filed"]
            if c["bankruptcy_anchor"] == "closed":
                when = bk.get("discharged") or bk.get("dismissed") or bk["filed"]
            filings.append(day(when))
        v["PR01"] = len(filings)
        v["PR02"] = min(self.age(d, ref) for d in filings) if filings else None
        v["PR03"] = 1 if any(self.in_last(d, ref, 24) for d in filings) else 0

        inqs = sorted(
            (day(q["date"]), q["subscriber_type"]) for q in b.get("inquiries", [])
        )
        v["IQ01"] = self.inquiries(inqs, ref, 6)
        v["IQ02"] = self.inquiries(inqs, ref, 12)
        kept = [d for d, k in inqs if k not in c["inquiry_ignored_subscribers"]]
        v["IQ03"] = self.age(max(kept), ref) if kept else None
        v["IQ04"] = self.inquiries(inqs, ref, 12, kinds={"BC"}, shopping=False)

        v["FL01"] = 1 if any(x["disputed"] for x in trades) else 0
        v["FL02"] = 1 if set(b.get("alerts", [])) & set(c["identity_alerts"]) else 0
        live = [x for x in trades if not x["terminated"]]
        v["FL03"] = 1 if live and all(x["au"] for x in live) else 0
        v["TR01"] = len([x for x in own if self.in_last(x["reported"], ref, 6)])
        v["TR02"] = sum(x["bal"] for x in opn)
        total = 0
        for x in opn:
            if x["portfolio_type"] in c["available_limit_portfolios"]:
                total += (
                    x["base"] if c["available_uses_base"] else x.get("credit_limit")
                ) or 0
            elif not (x["mort"] and c["available_leaves_out_mortgages"]):
                total += x.get("highest_credit") or 0
        v["TR03"] = total
        monthly = app["annual_income"] // 12
        v["TR04"] = pct(v["IN03"], monthly) if monthly > 0 else None
        v["TR05"] = len([x for x in opn if x["bal"] > 0])
        return v

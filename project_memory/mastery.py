"""Evidence-based learning state, derived from ordered observed attempts."""

from datetime import date, timedelta


def evaluate(attempts):
    state = "unassessed"
    streak = 0
    last_independent = None
    due = None
    for attempt in attempts:
        outcome = attempt["outcome"]
        day = date.fromisoformat(attempt["observed_on"])
        if outcome == "explained":
            if state == "unassessed":
                state, due = "covered", day
        elif outcome == "incorrect":
            state, streak, last_independent, due = "needs_review", 0, None, day
        elif outcome == "assisted_correct":
            state, streak, last_independent, due = "assisted", 0, None, day + timedelta(days=1)
        elif outcome == "independent_correct":
            if last_independent != day:
                streak += 1
            last_independent = day
            state = "stable" if streak >= 2 else "independent"
            due = day + timedelta(days=7 if streak >= 2 else 1)
    return {
        "state": state,
        "independent_days": streak,
        "review_due": due.isoformat() if due else None,
    }

"""Select due reviews before new topics; retain prerequisite explanations."""

def recommend(points, today, limit):
    by_id = {point["id"]: point for point in points}
    due = [
        point for point in points
        if point["review_due"] and point["review_due"] <= today
    ]
    priority = {"needs_review": 0, "assisted": 1, "covered": 2, "independent": 3, "stable": 4}
    # Probability only breaks ties with sufficient evidence. Rule-based review
    # deadlines and explicit errors retain priority.
    due.sort(key=lambda point: (
        priority[point["state"]], point["review_due"],
        point["bkt_probability"] if point["bkt_observations"] >= 3 else 1.0,
    ))
    ready = [
        point for point in points
        if point["state"] == "unassessed" and all(
            by_id[parent]["state"] in ("independent", "stable")
            for parent in point["prerequisites"]
        )
    ]
    return [
        {"id": point["id"], "name": point["name"], "reference": point["reference"],
         "reason": "到期复测或补薄弱点" if point in due else "前置知识已有独立作答证据",
         "state": point["state"], "bkt_probability": point["bkt_probability"],
         "bkt_observations": point["bkt_observations"]}
        for point in (due + ready)[:limit]
    ]

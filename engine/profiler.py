from datetime import datetime
from typing import Any, Dict, List


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def profile_manager(
    transfers: List[Dict[str, Any]],
    history: Dict[str, Any],
    events: List[Dict[str, Any]],
    elements_by_id: Dict[int, Dict[str, Any]],
) -> Dict[str, Any]:
    """Build a lightweight behavioral fingerprint for an FPL manager."""
    current_history = history.get("current", []) or []
    events_by_id = {e["id"]: e for e in events if "id" in e}

    # 1. Hit tolerance
    hits_taken = sum(1 for gw in current_history if (gw.get("event_transfers_cost") or 0) > 0)
    total_hit_cost = sum(gw.get("event_transfers_cost") or 0 for gw in current_history)
    gws_played = max(1, len(current_history))
    hit_rate = hits_taken / gws_played

    if hit_rate >= 0.35 or total_hit_cost >= 16:
        hit_tolerance = "high"
    elif hit_rate >= 0.15 or total_hit_cost >= 8:
        hit_tolerance = "medium"
    else:
        hit_tolerance = "low"

    # 2. Transfer timing (early vs. late)
    hours_before_deadline = []
    for tx in transfers:
        tx_time = _parse_iso(tx.get("time", ""))
        ev = events_by_id.get(tx.get("event"))
        deadline = _parse_iso(ev.get("deadline_time", "")) if ev else None
        if tx_time and deadline:
            diff_hours = (deadline - tx_time).total_seconds() / 3600.0
            if 0 <= diff_hours <= 336:
                hours_before_deadline.append(diff_hours)

    avg_hours_early = (
        sum(hours_before_deadline) / len(hours_before_deadline)
        if hours_before_deadline
        else 48.0
    )
    if avg_hours_early >= 96:
        timing_style = "early"
    elif avg_hours_early <= 24:
        timing_style = "late"
    else:
        timing_style = "balanced"

    # 3. Template vs. differential bias
    ownerships = []
    for tx in transfers:
        el = elements_by_id.get(tx.get("element_in"))
        if el:
            try:
                ownerships.append(float(el.get("selected_by_percent") or 0.0))
            except (TypeError, ValueError):
                pass

    avg_buy_ownership = sum(ownerships) / len(ownerships) if ownerships else 15.0
    if avg_buy_ownership >= 22.0:
        template_bias = "template"
    elif avg_buy_ownership <= 10.0:
        template_bias = "differential"
    else:
        template_bias = "balanced"

    tags = []
    if hit_tolerance == "high":
        tags.append("Hit Taker")
    elif hit_tolerance == "low":
        tags.append("Patient / No Hits")

    if timing_style == "early":
        tags.append("Early Mover")
    elif timing_style == "late":
        tags.append("Deadline Waiter")

    if template_bias == "template":
        tags.append("Template")
    elif template_bias == "differential":
        tags.append("Differential Hunter")

    return {
        "hit_tolerance": hit_tolerance,
        "hit_rate": round(hit_rate, 2),
        "total_hit_cost": total_hit_cost,
        "timing_style": timing_style,
        "avg_hours_before_deadline": round(avg_hours_early, 1),
        "template_bias": template_bias,
        "avg_buy_ownership": round(avg_buy_ownership, 1),
        "tags": tags,
        "weights": {
            "allow_extra_hit_move": hit_tolerance == "high",
            "template_multiplier": 1.25 if template_bias == "template" else (0.85 if template_bias == "differential" else 1.0),
            "form_weight": 1.25 if timing_style == "early" else 1.0,
        },
    }
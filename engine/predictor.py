from typing import Any, Optional


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _sell_score(player: dict[str, Any]) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []

    status = player.get("status", "a")
    chance = player.get("chance_of_playing_next_round")
    form = _to_float(player.get("form"))
    tx_out = int(player.get("transfers_out_event") or 0)

    # Injury / suspension risk
    if status in ("i", "s", "u"):
        score += 60
        reasons.append("Injured/Out")
    elif status == "d" or (chance is not None and chance < 75):
        score += 35
        reasons.append(f"Doubt ({chance}%)" if chance is not None else "Doubtful")

    # Cold form
    if form < 2.0:
        score += 20
        reasons.append(f"Cold form ({form:.1f})")
    elif form < 3.5:
        score += 8

    # Selling pressure
    if tx_out >= 100000:
        score += 20
        reasons.append("Heavy sales")
    elif tx_out >= 30000:
        score += 10

    return score, reasons


def _buy_score(
    player: dict[str, Any],
    template_multiplier: float = 1.0,
    form_weight: float = 1.0,
) -> float:
    status = player.get("status", "a")
    chance = player.get("chance_of_playing_next_round")
    if status in ("i", "s", "u") or (chance is not None and chance < 75):
        return -1.0

    form = _to_float(player.get("form"))
    tx_in = int(player.get("transfers_in_event") or 0)
    ownership = _to_float(player.get("selected_by_percent"))

    return (
        (form * 8.0 * form_weight)
        + (tx_in / 15000.0)
        + (ownership * 0.4 * template_multiplier)
    )


def predict_moves(
    picks: list[dict[str, Any]],
    elements_by_id: dict[int, dict[str, Any]],
    bank: int = 0,
    max_moves: int = 3,
    profile: Optional[dict[str, Any]] = None,
    transfers: Optional[list[dict[str, Any]]] = None,
    recently_sold_ids: Optional[set[int]] = None,
) -> list[dict[str, Any]]:
    owned_ids = {p["element"] for p in picks}
    if not owned_ids:
        return []

    sold_ids: set[int] = set(recently_sold_ids or ())
    if not sold_ids and transfers:
        sold_ids = {
            int(tx["element_out"])
            for tx in transfers[:25]
            if tx.get("element_out") is not None
        }
    weights = (profile or {}).get("weights", {})
    template_multiplier = float(weights.get("template_multiplier", 1.0))
    form_weight = float(weights.get("form_weight", 1.0))
    allow_extra_hit = bool(weights.get("allow_extra_hit_move", False))

    effective_max = max_moves + (1 if allow_extra_hit else 0)

    # Score squad weak links
    sell_candidates = []
    for p in picks:
        el = elements_by_id.get(p["element"])
        if not el:
            continue
        score, reasons = _sell_score(el)
        sell_candidates.append((score, el, reasons))

    sell_candidates.sort(key=lambda x: x[0], reverse=True)

    # Pre-rank all buyable players by position (1=GK, 2=DEF, 3=MID, 4=FWD)
    targets_by_pos: dict[int, list[tuple[float, dict[str, Any]]]] = {1: [], 2: [], 3: [], 4: []}
    for el in elements_by_id.values():
        if el["id"] in owned_ids:
            continue
        b_score = _buy_score(
            el,
            template_multiplier=template_multiplier,
            form_weight=form_weight,
        )
        if b_score > 0:
            pos = el.get("element_type")
            if pos in targets_by_pos:
                targets_by_pos[pos].append((b_score, el))

    for pos in targets_by_pos:
        targets_by_pos[pos].sort(key=lambda x: x[0], reverse=True)

    predictions = []
    used_buys: set[int] = set()
    budget_cushion = max(bank, 0) + 15  # allow ~£1.5m flexibility

    for s_score, out_el, reasons in sell_candidates:
        if len(predictions) >= effective_max:
            break
        pos = out_el.get("element_type")
        max_price = (out_el.get("now_cost") or 0) + budget_cushion

        best_in = None
        for b_score, in_el in targets_by_pos.get(pos, []):
            if in_el["id"] in used_buys:
                continue
            if (in_el.get("now_cost") or 0) <= max_price:
                best_in = in_el
                used_buys.add(in_el["id"])
                break

        if best_in:
            predictions.append({
                "element_out": out_el["id"],
                "element_in": best_in["id"],
                "out": out_el["web_name"],
                "in": best_in["web_name"],
                "reason": reasons[0] if reasons else "Upgrade",
                "score": round(s_score, 1),
            })

    return predictions
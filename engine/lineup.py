from typing import Any, Dict, List, Optional

VALID_FORMATIONS = [
    (3, 4, 3),
    (3, 5, 2),
    (4, 3, 3),
    (4, 4, 2),
    (4, 5, 1),
    (5, 3, 2),
    (5, 4, 1),
]


def _pick_captain_and_vc(
    starting_xi: List[Dict[str, Any]],
    xi_sorted: List[Dict[str, Any]],
    captain_history: Optional[Dict[int, int]] = None,
    last_captain_id: Optional[int] = None,
    profile: Optional[Dict[str, Any]] = None,
    vc_gk_override_margin: float = 4.0,
) -> tuple[Optional[int], Optional[int]]:
    if not starting_xi:
        return None, None

    def _effective_score(player: Dict[str, Any]) -> float:
        pid = player.get("id")
        base = float(player.get("pred_score", 0.0) or 0.0)
        history_bonus = float((captain_history or {}).get(pid, 0.0) or 0.0)
        streak_bonus = 1.5 if (last_captain_id is not None and pid == last_captain_id) else 0.0
        return base + history_bonus + streak_bonus

    pool = xi_sorted or starting_xi
    ranked = sorted(pool, key=_effective_score, reverse=True)
    captain_id = ranked[0].get("id")

    remaining_pool = [p for p in ranked if p.get("id") != captain_id]
    if not remaining_pool:
        return captain_id, None

    outfield_pool = [p for p in remaining_pool if p.get("element_type") != 1]
    best_remaining = remaining_pool[0]

    if outfield_pool:
        best_outfield = outfield_pool[0]
        if (
            best_remaining.get("element_type") == 1
            and _effective_score(best_remaining) - _effective_score(best_outfield) < vc_gk_override_margin
        ):
            return captain_id, best_outfield.get("id")

    return captain_id, best_remaining.get("id") 

    def cap_score(p: Dict[str, Any]) -> float:
        pid = p["id"]
        base = float(p.get("pred_score", 0.0))

        # Historical captain share (0.0 to 1.0) + small streak nudge
        raw_count = float(history.get(pid, 0))
        share = min(1.0, raw_count / max_history)
        streak_bonus = 1.5 if (last_captain_id is not None and pid == last_captain_id) else 0.0

        # Penalize unavailable/flagged players from taking the armband
        status = p.get("status", "a")
        chance = p.get("chance_of_playing_next_round")
        avail_penalty = 0.0
        if status in ("i", "s", "u"):
            avail_penalty = 100.0
        elif status == "d" or (chance is not None and chance < 75):
            avail_penalty = 20.0

        return base + (share * 12.0 * loyalty_weight) + streak_bonus - avail_penalty

    ranked = sorted(starting_xi, key=cap_score, reverse=True)
    captain_id = ranked[0]["id"]

    # Prefer a different player for VC when possible
    vc_candidates = [p for p in ranked if p["id"] != captain_id]
    if vc_candidates:
        vc_id = vc_candidates[0]["id"]
    elif len(xi_sorted) > 1:
        vc_id = xi_sorted[1]["id"]
    else:
        vc_id = captain_id

    return captain_id, vc_id
def _player_score(player: Dict[str, Any]) -> float:
    """Estimate next-GW expected score using ep_next/form and availability."""
    try:
        ep = float(player.get("ep_next") or 0.0)
    except (TypeError, ValueError):
        ep = 0.0

    try:
        form = float(player.get("form") or 0.0)
    except (TypeError, ValueError):
        form = 0.0

    chance = player.get("chance_of_playing_next_round")
    if chance is None:
        avail = 1.0
    else:
        try:
            avail = max(0.0, min(1.0, float(chance) / 100.0))
        except (TypeError, ValueError):
            avail = 1.0

    base = ep if ep > 0 else form
    return round(base * avail, 2)


def predict_lineup(
    squad: List[Dict[str, Any]],
    captain_history: Optional[Dict[int, int]] = None,
    last_captain_id: Optional[int] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Given a 15-man squad (dicts containing id, web_name, element_type, etc.),
    return the predicted Starting XI, ordered bench, formation, and C/VC.
    """
    if not squad:
        return {"starting_xi": [], "bench": [], "formation": "", "captain_id": None, "vice_captain_id": None}

    scored = []
    for p in squad:
        item = dict(p)
        item["pred_score"] = _player_score(p)
        scored.append(item)

    gks = sorted([p for p in scored if p.get("element_type") == 1], key=lambda x: x["pred_score"], reverse=True)
    defs = sorted([p for p in scored if p.get("element_type") == 2], key=lambda x: x["pred_score"], reverse=True)
    mids = sorted([p for p in scored if p.get("element_type") == 3], key=lambda x: x["pred_score"], reverse=True)
    fwds = sorted([p for p in scored if p.get("element_type") == 4], key=lambda x: x["pred_score"], reverse=True)

    start_gk = gks[0] if gks else None
    bench_gk = gks[1] if len(gks) > 1 else None

        TIE_MARGIN = 0.3

    best_formation = (4, 4, 2)
    best_outfield: List[Dict[str, Any]] = []
    candidates = []

    for d_n, m_n, f_n in VALID_FORMATIONS:
        if len(defs) < d_n or len(mids) < m_n or len(fwds) < f_n:
            continue

        formation = (d_n, m_n, f_n)
        xi_out = defs[:d_n] + mids[:m_n] + fwds[:f_n]
        total = round(sum(p["pred_score"] for p in xi_out), 2)

        # Measure the strength of the marginal starter
        # in each positional group.
        depth_score = (
            defs[d_n - 1]["pred_score"]
            + mids[m_n - 1]["pred_score"]
            + fwds[f_n - 1]["pred_score"]
        )

        candidates.append({
            "formation": formation,
            "players": xi_out,
            "total": total,
            "depth_score": depth_score,
        })

    if candidates:
        best_score = max(c["total"] for c in candidates)

        # Only consider formations within the tie margin
        # of the highest-scoring legal formation.
        near_ties = [
            c for c in candidates
            if round(best_score - c["total"], 2) <= TIE_MARGIN
        ]

        winner = max(
            near_ties,
            key=lambda c: (
                c["depth_score"],
                c["formation"] != (3, 4, 3),
                c["total"],
            ),
        )

        best_formation = winner["formation"]
        best_outfield = winner["players"]

    starting_xi = ([start_gk] if start_gk else []) + best_outfield
    starting_ids = {p["id"] for p in starting_xi}

    outfield_bench = sorted(
        [p for p in scored if p.get("element_type") != 1 and p["id"] not in starting_ids],
        key=lambda x: x["pred_score"],
        reverse=True,
    )
    bench = ([bench_gk] if bench_gk else []) + outfield_bench

    xi_sorted = sorted(starting_xi, key=lambda x: x["pred_score"], reverse=True)
    captain_id, vice_captain_id = _pick_captain_and_vc(
        starting_xi,
        xi_sorted,
        captain_history=captain_history,
        last_captain_id=last_captain_id,
        profile=profile,
    )

    return {
        "starting_xi": starting_xi,
        "bench": bench,
        "formation": f"{best_formation[0]}-{best_formation[1]}-{best_formation[2]}",
        "captain_id": captain_id,
        "vice_captain_id": vice_captain_id,
    }
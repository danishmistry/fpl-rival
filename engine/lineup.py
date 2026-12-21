from typing import Any, Dict, List

VALID_FORMATIONS = [
    (3, 4, 3),
    (3, 5, 2),
    (4, 3, 3),
    (4, 4, 2),
    (4, 5, 1),
    (5, 3, 2),
    (5, 4, 1),
]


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


def predict_lineup(squad: List[Dict[str, Any]]) -> Dict[str, Any]:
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

    best_score = -1.0
    best_formation = (4, 4, 2)
    best_outfield: List[Dict[str, Any]] = []

    for d_n, m_n, f_n in VALID_FORMATIONS:
        if len(defs) < d_n or len(mids) < m_n or len(fwds) < f_n:
            continue
        xi_out = defs[:d_n] + mids[:m_n] + fwds[:f_n]
        total = sum(p["pred_score"] for p in xi_out)
        if total > best_score:
            best_score = total
            best_formation = (d_n, m_n, f_n)
            best_outfield = xi_out

    starting_xi = ([start_gk] if start_gk else []) + best_outfield
    starting_ids = {p["id"] for p in starting_xi}

    outfield_bench = sorted(
        [p for p in scored if p.get("element_type") != 1 and p["id"] not in starting_ids],
        key=lambda x: x["pred_score"],
        reverse=True,
    )
    bench = ([bench_gk] if bench_gk else []) + outfield_bench

    xi_sorted = sorted(starting_xi, key=lambda x: x["pred_score"], reverse=True)
    captain_id = xi_sorted[0]["id"] if xi_sorted else None
    vice_captain_id = xi_sorted[1]["id"] if len(xi_sorted) > 1 else None

    return {
        "starting_xi": starting_xi,
        "bench": bench,
        "formation": f"{best_formation[0]}-{best_formation[1]}-{best_formation[2]}",
        "captain_id": captain_id,
        "vice_captain_id": vice_captain_id,
    }
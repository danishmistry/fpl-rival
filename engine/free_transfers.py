def calc_free_transfers(
    chips: list[dict],
    transfers: list[dict],
    target_gw: int,
) -> int:
    """Calculates banked FTs heading into target_gw (5-FT cap, WC/FH preserve FTs)."""
    chip_map = {c["event"]: c["name"] for c in (chips or [])}
    tx_counts: dict[int, int] = {}
    for t in (transfers or []):
        gw = t["event"]
        tx_counts[gw] = tx_counts.get(gw, 0) + 1

    fts = 1  # Entering GW2
    for gw in range(2, target_gw):
        chip = chip_map.get(gw)
        if chip in ("wildcard", "freehit"):
            # WC/FH retain the entering balance: no spend and no extra FT.
            continue
        else:
            used = tx_counts.get(gw, 0)
            fts = max(0, fts - used)
            fts = min(5, fts + 1)
    return fts

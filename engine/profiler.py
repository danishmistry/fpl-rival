"""Manager transfer profile, including recent transfer-count behaviour."""
from datetime import datetime

def _parse_iso(ts):
    if not ts: return None
    try: return datetime.fromisoformat(ts.replace('Z','+00:00'))
    except ValueError: return None


def _transfer_behaviour(history, window=8, minimum_samples=3):
    """Learn counts from normal gameweeks; missing counts are not zeroes.

    A recency-weighted mode predicts the most common recent transfer count.
    It is a transparent heuristic, not a calibrated probability model.
    """
    excluded = {
        int(chip["event"])
        for chip in (history.get("chips") or [])
        if chip.get("name") in ("wildcard", "freehit")
        and chip.get("event") is not None
    }
    by_event = {}
    for row in history.get("current", []) or []:
        event = row.get("event")
        count = row.get("event_transfers")
        if event is None or count is None:
            continue
        try:
            event = int(event)
            count = int(count)
        except (TypeError, ValueError):
            continue
        if event <= 1 or event in excluded or count < 0:
            continue
        by_event[event] = count
    counts = [by_event[event] for event in sorted(by_event)[-window:]]
    support = {}
    for weight, count in enumerate(counts, start=1):
        support[count] = support.get(count, 0) + weight
    typical = None
    if len(counts) >= minimum_samples:
        # Conservative tie-break: choose fewer moves when support is equal.
        typical = max(support, key=lambda count: (support[count], -count))
    return {
        "samples": len(counts),
        "window": window,
        "typical_transfer_count": typical,
        "zero_transfer_rate": round(counts.count(0) / len(counts), 2) if counts else None,
    }

def profile_manager(transfers,history,events,elements_by_id):
    current_history = history.get('current',[]) or []
    events_by_id = {e['id']:e for e in events if 'id' in e}
    hits_taken = sum(1 for gw in current_history if (gw.get('event_transfers_cost') or 0)>0)
    total_hit_cost = sum(gw.get('event_transfers_cost') or 0 for gw in current_history)
    hit_rate = hits_taken/max(1,len(current_history))
    hit_tolerance = 'high' if hit_rate>=0.35 or total_hit_cost>=16 else ('medium' if hit_rate>=0.15 or total_hit_cost>=8 else 'low')
    hours_before_deadline = []
    for tx in transfers:
        tx_time = _parse_iso(tx.get('time',''))
        ev = events_by_id.get(tx.get('event'))
        deadline = _parse_iso(ev.get('deadline_time','')) if ev else None
        if tx_time and deadline:
            diff_hours = (deadline-tx_time).total_seconds()/3600.0
            if 0<=diff_hours<=336: hours_before_deadline.append(diff_hours)
    avg_hours_early = sum(hours_before_deadline)/len(hours_before_deadline) if hours_before_deadline else 48.0
    timing_style = 'early' if avg_hours_early>=96 else ('late' if avg_hours_early<=24 else 'balanced')
    ownerships = []
    for tx in transfers:
        el = elements_by_id.get(tx.get('element_in'))
        if el:
            try: ownerships.append(float(el.get('selected_by_percent') or 0.0))
            except (TypeError,ValueError): pass
    avg_buy_ownership = sum(ownerships)/len(ownerships) if ownerships else 15.0
    template_bias = 'template' if avg_buy_ownership>=22.0 else ('differential' if avg_buy_ownership<=10.0 else 'balanced')
    transfer_behaviour = _transfer_behaviour(history)
    tags = []
    if hit_tolerance=='high': tags.append('Hit Taker')
    elif hit_tolerance=='low': tags.append('Patient / No Hits')
    if timing_style=='early': tags.append('Early Mover')
    elif timing_style=='late': tags.append('Deadline Waiter')
    if template_bias=='template': tags.append('Template')
    elif template_bias=='differential': tags.append('Differential Hunter')
    return dict(transfer_behaviour=transfer_behaviour,hit_tolerance=hit_tolerance,hit_rate=round(hit_rate,2),total_hit_cost=total_hit_cost,timing_style=timing_style,avg_hours_before_deadline=round(avg_hours_early,1),template_bias=template_bias,avg_buy_ownership=round(avg_buy_ownership,1),tags=tags,weights=dict(allow_extra_hit_move=hit_tolerance=='high',template_multiplier=1.25 if template_bias=='template' else (0.85 if template_bias=='differential' else 1.0),form_weight=1.25 if timing_style=='early' else 1.0))

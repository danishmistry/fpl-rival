"""Rank transfers within a history-led move limit and the hit allowance."""
from typing import Any, Optional

def _to_float(val, default=0.0):
    try: return float(val)
    except (TypeError, ValueError): return default

def _sell_score(player):
    score, reasons = 0.0, []
    status = player.get('status','a')
    chance = player.get('chance_of_playing_next_round')
    form = _to_float(player.get('form'))
    tx_out = int(player.get('transfers_out_event') or 0)
    if status in ('i','s','u'):
        score += 60
        reasons.append('Injured/Out')
    elif status == 'd' or (chance is not None and chance < 75):
        score += 35
        reasons.append(f'Doubt ({chance}%)' if chance is not None else 'Doubtful')
    if form < 2.0:
        score += 20
        reasons.append(f'Cold form ({form:.1f})')
    elif form < 3.5: score += 8
    if tx_out >= 100000:
        score += 20
        reasons.append('Heavy sales')
    elif tx_out >= 30000: score += 10
    return score,reasons

def _buy_score(player, template_multiplier=1.0, form_weight=1.0):
    status = player.get('status','a')
    chance = player.get('chance_of_playing_next_round')
    if status in ('i','s','u') or (chance is not None and chance < 75): return -1.0
    return (_to_float(player.get('form'))*8.0*form_weight + int(player.get('transfers_in_event') or 0)/15000.0 + _to_float(player.get('selected_by_percent'))*0.4*template_multiplier)

def predict_moves(picks,elements_by_id,bank=0,max_moves=3,profile=None,transfers=None,recently_sold_ids=None):
    owned_ids = {p['element'] for p in picks}
    if not owned_ids: return []
    sold_ids = set(recently_sold_ids or ())
    if not sold_ids and transfers:
        sold_ids = {int(tx['element_out']) for tx in transfers[:25] if tx.get('element_out') is not None}
    weights = (profile or {}).get('weights',{})
    template_multiplier = float(weights.get('template_multiplier',1.0))
    form_weight = float(weights.get('form_weight',1.0))
    allow_extra_hit = bool(weights.get('allow_extra_hit_move',False))
    # max_moves is the available free-transfer allowance supplied by main.py.
    # Hit tolerance permits an extra move; it does not force one.
    allowed_max = max(0, int(max_moves)) + (1 if allow_extra_hit else 0)
    behaviour = (profile or {}).get("transfer_behaviour", {})
    typical_count = behaviour.get("typical_transfer_count")
    if typical_count is not None and behaviour.get("samples", 0) >= 3:
        effective_max = min(allowed_max, max(0, int(typical_count)))
    else:
        # Preserve the previous cap when there is insufficient reliable history.
        effective_max = allowed_max
    if effective_max == 0:
        return []
    sell_candidates = []
    for p in picks:
        el = elements_by_id.get(p['element'])
        if not el: continue
        score,reasons = _sell_score(el)
        sell_candidates.append((score,el,reasons))
    sell_candidates.sort(key=lambda x:x[0],reverse=True)
    targets_by_pos = {1:[],2:[],3:[],4:[]}
    for el in elements_by_id.values():
        if el['id'] in owned_ids: continue
        b_score = _buy_score(el,template_multiplier=template_multiplier,form_weight=form_weight)
        if b_score>0:
            pos = el.get('element_type')
            if pos in targets_by_pos: targets_by_pos[pos].append((b_score,el))
    for pos in targets_by_pos: targets_by_pos[pos].sort(key=lambda x:x[0],reverse=True)
    predictions = []
    used_buys = set()
    budget_cushion = max(bank,0)+15
    for s_score,out_el,reasons in sell_candidates:
        if len(predictions)>=effective_max: break
        pos = out_el.get('element_type')
        max_price = (out_el.get('now_cost') or 0)+budget_cushion
        best_in = None
        for b_score,in_el in targets_by_pos.get(pos,[]):
            if in_el['id'] in used_buys: continue
            if (in_el.get('now_cost') or 0)<=max_price:
                best_in = in_el
                used_buys.add(in_el['id'])
                break
        if best_in:
            predictions.append(dict(element_out=out_el['id'],element_in=best_in['id'],out=out_el['web_name'],**{'in':best_in['web_name']},reason=reasons[0] if reasons else 'Upgrade',score=round(s_score,1)))
    return predictions

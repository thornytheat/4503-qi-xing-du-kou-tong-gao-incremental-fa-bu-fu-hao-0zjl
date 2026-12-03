from ..textscan import tokens
from .contracts import Candidate, Retrieval
from .matching import fuse, lexical, matched_ratio, reached_by


def domain_lanes(valid, demand, text):
    wanted = demand.facets.get('to_pier')
    time_span = demand.stop - demand.start
    crossings, piers = {}, {}
    for key, entry in valid.items():
        sailing = entry['attrs']
        if wanted is None and key not in text:
            continue
        crossings[key] = (demand.stop - sailing['depart']) / time_span
        if wanted is not None and sailing['landing'] == wanted:
            piers[key] = 1 + matched_ratio(tokens(sailing['dock']), demand.terms)
    return {'departure': crossings, 'landing-pier': piers}


def shortlist(snapshot, records, request, settings):
    if not records:
        return Retrieval((), {}, 'NO_ELIGIBLE_ENTRY')
    match, titles = lexical(request.terms, snapshot['postings'], records)
    by_feature = corroborate(request, records, domain_lanes(records, request, match))
    lanes = {**by_feature, 'register': match}
    blended = fuse(lanes, constant=settings.get('rank_constant', 14), channel_weight={'register': 1.0, **settings['channels']})
    if not blended:
        return Retrieval((), reached_by(lanes), 'NO_MATCHING_TERM')
    slots = []
    for record_id, weight, origin in blended:
        if len(slots) == settings.get('recall_budget', 90):
            break
        hit_terms = titles.get(record_id, ())
        slots.append(Candidate(record_id, origin, hit_terms, weight, records[record_id]))
    return Retrieval(tuple(slots), reached_by(lanes), 'RECALLED')

def corroborate(request, board, proposed):
    primary_route = proposed.get('landing-pier', {})
    compatible_route = proposed.get('departure', {})
    label = request.facets.get('to_pier')
    method = request.facets.get('bike_type')
    if label is None and method is None:
        return proposed
    evidence = batch_evidence(request, board, primary_route, compatible_route)
    selected = {}
    for lane, scores in proposed.items():
        adjusted = {}
        for identifier, point in scores.items():
            datum = evidence[identifier]
            penalty = datum['conflicting'] * 0.30
            excess = datum['alignment'] * 0.18
            if point > 0:
                adjusted[identifier] = point * (1.0 + excess - penalty)
        selected[lane] = adjusted
    return selected


def batch_evidence(request, approved, primary, compatibility):
    ideal = request.facets.get('to_pier')
    variant = request.facets.get('bike_type')
    wanted = set(request.terms)
    evaluated = {}
    for key, offer in approved.items():
        profile = offer['attrs']
        common = len(wanted.intersection(tokens(profile['dock'])))
        expected = ideal is not None and profile['landing'] != ideal
        selector = variant is not None and variant not in profile['bikes']
        agreement = ((key in primary) + (key in compatibility)) / 2
        room = max(0, profile['ramp_mm']) / (1 + max(0, profile['ramp_mm']) + profile['ramp_metres'])
        evaluated[key] = dict(alignment=agreement + min(common, 4) / 4 + room / 4,
                              conflicting=expected + selector)
    return evaluated

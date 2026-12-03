from .contracts import Decision, Offer
from .selection import batch_check, contract_check, allocate, departure_intervals


def corroboration(offer):
    routes = dict(offer.candidate.ranks)
    inventory = offer.candidate.card['attrs']
    score = offer.candidate.strength
    frame = {
        'primary_lane': routes.get('departure'),
        'confirming_lane': routes.get('landing-pier'),
        'capacity': inventory['capacity'],
        'ramp_metres': inventory['ramp_metres'],
        'ramp_mm': inventory['ramp_mm'],
        'retrieval_weight': round(score, 8),
    }
    return frame


def decide(recalled, demand, measures, settings, reader):
    prospects = recalled.ordered
    if not prospects:
        return Decision((), {}, recalled.reason)
    choice = allocate(prospects, demand, measures, settings, reader)
    options, omitted, reason = choice
    failures = dict(omitted)
    verified = []
    for offer in options:
        issue, controls = batch_check(offer.candidate.card['attrs'], offer)
        if issue is not None:
            failures[issue] = failures.get(issue, 0) + 1
            continue
        detail = {**offer.detail, 'controls': controls, 'corroboration': corroboration(offer), 'placement': allocation_rank(offer, len(verified) + 1)}
        verified.append(Offer(offer.candidate, offer.value, offer.reason, detail))
        if len(verified) >= demand.limit:
            break
    if options and not verified:
        reason = 'NO_VERIFIED_RESULT'
    if issue := contract_check(verified):
        return Decision((), {**failures, issue: 1}, 'INCONSISTENT_ISSUE_PLAN')
    differences = timely_alternatives(verified, demand, failures)
    checked = [Offer(offer.candidate, offer.value, offer.reason,
                     {**offer.detail, 'alternative_delta': differences.get(offer.candidate.key)}) for offer in verified]
    return Decision(tuple(checked), failures, reason)


def allocation_rank(option, next_position):
    detail = option.detail
    attribute = detail.get('check_in_before')
    constraint = detail.get('depart')
    authority = detail.get('dock')
    marker = {'original_position': next_position, 'accepted_unit': authority}
    marker['check_in_before'] = attribute
    if constraint is not None:
        marker['depart'] = constraint
    if authority is None:
        marker['authority_status'] = 'MISSING_AUTHORITY'
    else:
        marker['authority_status'] = 'DECLARED'
    return marker


def timely_alternatives(offers, desired, causes):
    if not offers:
        return {}
    baseline = offers[0].detail.get('check_in_before')
    substituted = {}
    for offer in offers[1:]:
        entry = offer.detail
        current = entry.get('check_in_before')
        if current is None or baseline is None:
            continue
        if isinstance(current, (int, float)) and type(current) is type(baseline):
            substituted[offer.candidate.key] = {'difference': abs(current - baseline), 'dock': entry.get('dock'),
                                                'minutes_window': (desired.stop - desired.start) // 60}
    return substituted

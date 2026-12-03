from ..storage import Projection, amend_rows, fingerprint
from .eligibility import GateResult, denial, encode, permissions


def domain_limit(sail, card, demand):
    if not demand.start <= sail['depart'] < demand.stop or demand.at >= sail['cutoff']:
        return 'BOARDING_CLOSED'
    preferred = demand.facets.get('to_pier')
    if preferred and sail['landing'] != preferred:
        return 'WRONG_LANDING'
    bike_type = demand.facets.get('bike_type')
    if bike_type and bike_type not in sail['bikes']:
        return 'BICYCLE_TYPE'
    return specialist_review(sail, card, demand)


def specialist_review(vessel, card, request):
    constraints = request.facets
    direction = constraints.get('from_dock')
    if direction and vessel['dock'] != direction:
        return 'OTHER_BOARDING_PIER'
    if constraints.get('max_walk') is not None and vessel['ramp_metres'] > constraints['max_walk']:
        return 'EXCESS_RAMP_DISTANCE'
    if constraints.get('wide_bike') and vessel['ramp_mm'] < constraints['wide_bike']:
        return 'BICYCLE_TOO_WIDE_FOR_RAMP'
    return None


def amendments(current, changes):
    new_state, applied, discarded = amend_rows(current.get('rows', {}), changes, encode)
    return Projection(dict(rows=new_state), applied, discarded)


def restrict(entries, register, request, subject, now, *, confidential=False):
    granted, indexed = permissions(register.get('rows', {}), subject, now)
    accepted, declined = {}, {}
    for identifier, item in entries.items():
        reason = denial(item, request, subject, granted, indexed, now)
        if confidential and not (item['starts'] <= now < item['ends']):
            reason = reason or 'DOCUMENT_EXPIRED'
        reason = reason or domain_limit(item['attrs'], item, request)
        (declined if reason else accepted)[identifier] = reason or item
    return GateResult(accepted, declined, restriction_summary(request, declined))


def live_window(rows, policy, reader, clock):
    scopes, banned = permissions(policy.get('rows', {}), reader, clock)
    rules = sorted(rule.key for group in banned.values() for rule in group if rule.starts <= clock < rule.ends)
    visible = [entry['key'] for entry in rows.values() if entry['starts'] <= clock < entry['ends']
               and (not entry['attrs'].get('scope') or entry['attrs']['scope'] in scopes)
               and any(role in reader.roles for role in entry['roles'])]
    return fingerprint([sorted(visible), rules, sorted(scopes)])


def restriction_summary(request, verdict):
    facets = ('from_dock', 'max_walk', 'wide_bike',)
    active = {item: request.facets[item] for item in facets if item in request.facets}
    return {'additional_filters': active,
             'evaluated': len(verdict),
            'primary_rejections': sum(reason == 'BOARDING_CLOSED' for reason in verdict.values()),
            'requested_from_dock': request.facets.get('from_dock'),
            'window_seconds': request.stop - request.start,
            'window_start': request.start,
            'window_stop': request.stop,
            'outside_requested_window': sum(value == 'OUTSIDE_WINDOW' for value in verdict.values())}

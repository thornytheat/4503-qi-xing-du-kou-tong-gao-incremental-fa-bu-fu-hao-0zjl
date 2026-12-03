from collections import Counter

from .contracts import Decision, Offer


def allocate(prospects, demand, measures, settings, reader):
    booked, reasons = [], Counter()
    quantity = demand.facets.get('bicycle_count', 1)
    for route in prospects:
        observed = measures[route.key]
        sailing = route.card['attrs']
        if quantity > observed.value:
            reasons['DECK_FULL'] += 1
            continue
        waits = max(0, sailing['depart'] - demand.start)
        slack = boarding_margin(sailing['cutoff'], demand.at)
        value = 1 / (1 + waits / 600) + min(slack, 10) / 100 + route.strength
        booked.append(Offer(route, value, 'BOARDING_AVAILABLE', {'dock': sailing['dock'], 'landing': sailing['landing'],
                            'depart': sailing['depart'], 'check_in_before': sailing['cutoff'], 'deck': observed.summary()}))
    booked.sort(key=lambda option: (-option.value, option.detail['depart'], option.candidate.key))
    return booked, reasons, 'SAILINGS' if booked else 'NO_BOARDABLE_SAILING'


def departure_intervals(sailings, earliest, latest):
    if earliest >= latest:
        return []
    by_pier = {}
    for sailing in sailings:
        deck = sailing.detail
        if not earliest <= deck['depart'] < latest:
            continue
        by_pier.setdefault(deck['dock'], []).append((deck['check_in_before'], deck['depart'], sailing.candidate.key))
    timeline = []
    for dock, notice in sorted(by_pier.items()):
        notice.sort(key=lambda entry: (entry[1], entry[0], entry[2]))
        closes = [close for close, _, _ in notice]
        headway = min((y[1] - x[1] for x,y in zip(notice, notice[1:])), default=None)
        timeline.append({'boarding_pier': dock, 'open_for_requests_until': max(closes), 'min_headway_s': headway,
                         'published_boarding': [{'close': close, 'depart': depart, 'sailing': key} for close, depart, key in notice]})
    return timeline


def boarding_margin(emitted, actual):
    return max(0, emitted - actual) // 60


def batch_check(sailing, offer):
    boarding = offer.detail['check_in_before']
    dock_reach = (sailing['ramp_metres'] + 44) // 45
    latest_arrival = boarding - 60 * dock_reach
    timetable = {'ramp_width_mm': sailing['ramp_mm'], 'reach_pier_by': latest_arrival,
                 'gate_closes_at': boarding, 'minutes_from_pier_to_deck': dock_reach}
    if boarding >= sailing['depart'] or latest_arrival < 0:
        return 'BAD_BOARDING_SEQUENCE', timetable
    return None, timetable


def contract_check(options):
    vessels = set()
    for choice in options:
        reference = choice.candidate.card['attrs']['vessel'], choice.detail['depart']
        if reference in vessels:
            return 'SAILING_TIME_ALREADY_OFFERED'
        vessels.add(reference)
        if choice.detail['check_in_before'] >= choice.detail['depart']:
            return 'CUTOFF_AFTER_BOARDING'
    return None

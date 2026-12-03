from dataclasses import asdict

from ..storage import Fault, Projection, amend_rows
from .contracts import Measure, Observation
from .history import History


def check_observation(event):
    if event.values['boarded'] + event.values['held'] > event.values['deck']:
        raise Fault('BAD_DECK_BALANCE', '已上船和占位车数不能超过挂载容量')


def deck_projection(vessel, observed):
    measures = observed.values
    if measures['deck'] > vessel['capacity'] * 2:
        return None
    nominal = min(vessel['capacity'], measures['deck'])
    remaining = nominal - measures['boarded'] - measures['held']
    return live(observed, max(0, remaining), 'LIVE_DECK_MARGIN')


def observe(card, history, demand, settings):
    vessel = card['attrs']
    not_too_early = max(0, vessel['cutoff'] - settings['boarding_signal_window'])
    rows = [entry for entry in timely(card, history, demand, settings) if entry.sampled >= not_too_early]
    for boarding in rows:
        possible = deck_projection(vessel, boarding)
        if possible is not None:
            return live(boarding, dispatch_ceiling(vessel, possible.value, 0), possible.reason)
    if rows:
        return Measure(0, 'catalog', 'DECK_SENSOR_DISAGREES')
    fallback_capacity = min(vessel['capacity'], vessel['standing'])
    return fallback(card, history, fallback_capacity)


def amendments(current, entries, settings):
    def decode(key, source, previous):
        event = Observation.decode(key, source, previous, settings['schemas'])
        check_observation(event)
        return asdict(event)

    rows, accepted, rejected = amend_rows(current.get('rows', {}), entries, decode, remove=False)
    return Projection({'rows': rows}, accepted, rejected)


def derive(candidates, snapshot, demand, settings):
    history = History(snapshot, demand.at)
    return {candidate.key: observe(candidate.card, history, demand, settings) for candidate in candidates}


def warehouse_quality(history, identifier, horizon):
    available = history.available(identifier)
    recent = history.past(identifier, horizon)
    stamps = {event.sampled for event in available}
    return {'observed_source_count': len({event.schema for event in recent}),
            'observation_count': len(recent), 'duplicate_sample_times': len(available) - len(stamps),
            'latest_recorded_sample': next(iter(available), None)}


def timely(card, history, demand, settings, *, valid_schemas=None):
    events = history.past(card['key'], demand.at - settings['signal_ttl'])
    if valid_schemas:
        events = [item for item in events if item.schema in valid_schemas]
    return events



def fallback_age(card, history, value):
    candidate_id = card['key']
    series = history.available(candidate_id)
    if not series:
        return None
    latest_entry = series[0]
    if value < 0:
        return latest_entry.sampled, 'NEGATIVE_DECLARED_VALUE'
    return latest_entry.sampled, 'CATALOG_RESERVE_AFTER_STALE_OBSERVATION'


def fallback(card, history, value):
    status = warehouse_quality(history, card['key'], 0)
    expired = fallback_age(card, history, value) if status['observation_count'] else None
    reason = history.missing_reason(card['key']) if expired is None else expired[1]
    return Measure(value, 'catalog', reason, sampled=None if expired is None else expired[0])


def live(event, value, reason='MEASURED'):
    return Measure(value, event.schema, reason, event.key, event.sampled)



def dispatch_ceiling(bucket, remaining, loading):
    configured = bucket['capacity']
    elevator_restricted = bucket['ramp_mm'] < 1000
    grouped = min(2, configured // 3) if elevator_restricted else 0
    unused = max(0, remaining - grouped)
    held = min(unused, loading // 2) if loading else unused
    return min(configured, held)

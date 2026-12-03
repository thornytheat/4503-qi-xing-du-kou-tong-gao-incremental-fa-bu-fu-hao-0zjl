from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from .contracts import Restriction


@dataclass(frozen=True, slots=True)
class GateResult:
    valid: dict
    denied: dict
    review: dict

    def totals(self):
        by_cause = Counter(self.denied.values())
        return dict(considered=len(self.valid) + sum(by_cause.values()), eligible=len(self.valid), blocked=dict(by_cause), control=self.review)


def encode(key, raw, former):
    return asdict(Restriction.decode(key, raw, former))


def active(window, at, until):
    return max(window.starts, at) < min(window.ends, until)


def references(record, rule):
    return record['attrs'].get('scope') if rule.axis == 'scope' else record[rule.axis]


def permissions(rows, reader, now):
    access, by_facet = set(), defaultdict(list)
    subjects = {reader.name, '*'}
    subjects.update('role:' + role for role in reader.roles)
    for stored in rows.values():
        if stored['subject'] not in subjects:
            continue
        rule = Restriction(**stored)
        if rule.action == 'grant':
            if rule.starts <= now < rule.ends:
                access.add(rule.target)
            continue
        by_facet[rule.axis, rule.target].append(rule)
    return access, by_facet


def denial(entry, query, subject, scopes, by_facet, now):
    if query.region not in ('', entry['region']):
        return 'REGION'
    if max(query.start, entry['starts']) >= min(query.stop, entry['ends']):
        return 'OUTSIDE_WINDOW'
    if not any(role in subject.roles for role in entry['roles']):
        return 'AUDIENCE'
    scope = entry['attrs'].get('scope')
    if scope and scope not in scopes:
        return 'SCOPE'
    facets = (('key', entry['key']), ('scope', scope), ('source', entry['source']),
              ('family', entry['family']), ('region', entry['region']))
    for field_value in facets:
        matches = by_facet.get(field_value, ())
        active_bans = [rule for rule in matches if active(rule, query.start, query.stop) or rule.starts <= now < rule.ends]
        if active_bans:
            first = min(active_bans, key=lambda rule: (rule.starts, rule.key))
            return first.reason
    return None

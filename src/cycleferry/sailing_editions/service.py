from ..storage import Fault, Projection, amend_rows
from .contracts import Card
from .postings import overlap, revise


def ensure_domain_values(stock):
    if stock['standing'] > stock['capacity'] or stock['ramp_mm'] < 500:
        raise Fault('BOARDING_CERTIFICATE', '业务属性超出登记范围')


def authorize_change(card, old):
    ensure_domain_values(card['attrs'])
    sail = card['attrs']
    if sail['depart'] - sail['cutoff'] < 60:
        raise Fault('TOO_SHORT_FOR_BOARDING', '自行车查验至少提前 60 秒关闭')
    if not card['starts'] <= sail['cutoff'] < sail['depart'] < card['ends']:
        raise Fault('SAILING_OUTSIDE_EDITION', '登船截止与发船须位于公布时窗内')
    if old and (sail['line'], sail['vessel']) != (old['attrs']['line'], old['attrs']['vessel']):
        raise Fault('SAILING_ID_REUSED', '改派航线或船须签发新班次编号')


def collision(key, rows, previous):
    proposed = rows.get(key)
    if proposed is None:
        return None
    attrs = proposed['attrs']
    for other in rows.values():
        if other['key'] != key and other['attrs']['vessel'] == attrs['vessel'] and other['attrs']['depart'] == attrs['depart']:
            return 'VESSEL_ALREADY_LISTED'
    return None


def warehouse_diff(current, changes, retired, touched):
    words, totals = revise(current.get('postings', {}), current.get('rows', {}), changes, touched)
    return dict(rows=changes, postings=words, retired=sorted(retired), index_delta=totals.summary())


def amendments(current, operations, settings):
    baseline = current.get('rows', {})
    tombstones = frozenset(current.get('retired', ()))

    def verify(identifier, form, former):
        entry = Card.decode(identifier, form, settings['attributes']).as_entry()
        authorize_change(entry, former)
        return entry

    candidate, accepted, invalid = amend_rows(baseline, operations, verify, tombstones=tombstones)
    approved = []
    failures = list(invalid)
    for identifier in accepted:
        code = collision(identifier, candidate, baseline)
        if code is None:
            approved.append(identifier)
            continue
        failures.append({'key': identifier, 'reason': code, 'message': '业务边界重叠，请调整更正单'})
        if identifier in baseline:
            candidate[identifier] = baseline[identifier]
        else:
            del candidate[identifier]
    withdrawals = tombstones.union(set(approved) - candidate.keys())
    return Projection(warehouse_diff(current, candidate, withdrawals, approved), tuple(approved), tuple(failures))


def restored(archived, present):
    withdrawn = set(present['retired']) | set(archived['retired'])
    view = {identifier: value for identifier, value in archived['rows'].items() if identifier not in withdrawn}
    replaced = [identifier for identifier, value in view.items() if value != present['rows'].get(identifier)]
    replaced.extend(present['rows'].keys() - view.keys())
    return warehouse_diff(present, view, withdrawn, replaced)

import json

from .storage import CHANNELS, Fault, fingerprint, integer, record, sequence, string
from .sailing_editions.service import amendments as catalog_amendments, restored
from .river_queries.service import amendments as term_amendments
from .boarding_rules.service import amendments as constraint_amendments
from .deck_counts.service import amendments as signal_amendments


class Operations:
    def __init__(self, settings):
        self.projections = {
            'catalog': lambda previous, rows: catalog_amendments(previous, rows, settings),
            'dictionary': term_amendments,
            'policy': constraint_amendments,
            'signals': lambda previous, rows: signal_amendments(previous, rows, settings),
        }

    def seed(self, ledger, sample):
        effective = integer(sample.get('effective'), 'effective')
        editions = {channel: ledger.edition(channel) for channel in CHANNELS}
        if all(editions.values()):
            return {name: edition.stamp() for name, edition in editions.items()}
        if any(editions.values()):
            raise Fault('PARTIAL_SEED', '数据库存在不完整的初始版本', 409)
        for channel, projector in self.projections.items():
            projection = projector({}, sample[channel])
            if projection.rejected:
                failures = ', '.join(row['reason'] for row in projection.rejected)
                raise Fault('INVALID_REGISTER', f'{channel} 初始登记册校验失败：{failures}')
            editions[channel] = ledger.append(channel, 0, effective, projection.data, 'initial')
        return {channel: edition.stamp() for channel, edition in editions.items()}

    def apply(self, ledger, action, body):
        if action not in ('stage', 'publish', 'cancel', 'rollback'):
            raise Fault('UNKNOWN_ACTION', '未登记的变更动作', 404)
        obj = record(body)
        ticket = string(obj.get('ticket'), 'ticket', 90)
        if action == 'stage':
            return self.stage(ledger, ticket, obj)
        if action == 'rollback':
            return self.rollback(ledger, ticket, obj)
        draft = ledger.draft(ticket)
        if draft is None:
            raise Fault('UNKNOWN_DRAFT', '没有此待处理单据', 404)
        if action == 'cancel':
            if draft['state'] == 'released':
                raise Fault('ALREADY_PUBLISHED', '已发布单据可发起独立回滚', 409)
            ledger.transition(ticket, 'cancelled')
            return {'ticket': ticket, 'state': 'cancelled'}
        return self.publish(ledger, ticket, draft, obj)

    def stage(self, ledger, ticket, body):
        channel = string(body.get('channel'), 'channel')
        if channel not in self.projections:
            raise Fault('UNKNOWN_CHANNEL', '未登记的变更册')
        base = integer(body.get('base'), 'base', 1)
        changes = sequence(body.get('operations'), 'operations')
        request = fingerprint(body)
        recorded = ledger.draft(ticket)
        if recorded:
            if recorded['requested'] != request:
                raise Fault('TICKET_CONFLICT', '此草稿已绑定其他操作', 409)
            result = {'ticket': ticket, 'channel': channel, 'state': recorded['state'], **json.loads(recorded['line_items'])}
            if channel == 'catalog':
                result['index_delta'] = json.loads(recorded['candidate'])['index_delta']
            return result
        if ledger.replay('rollback/' + ticket, request):
            raise Fault('TICKET_CONFLICT', '此编号已签发回滚', 409)
        current = ledger.require_base(channel, base)
        projection = self.projections[channel](current.data, changes)
        ledger.put_draft(ticket, channel, base, request, projection)
        result = {'ticket': ticket, 'channel': channel, 'state': 'staged', **projection.line_items()}
        if channel == 'catalog':
            result['index_delta'] = projection.data['index_delta']
        return result

    def publish(self, ledger, ticket, draft, body):
        effective = integer(body.get('effective'), 'effective')
        channel = draft['channel']
        changes = json.loads(draft['line_items'])
        if draft['state'] == 'released':
            edition = ledger.edition(channel, revision=draft['release_revision'])
            if edition.effective != effective:
                raise Fault('TICKET_CONFLICT', '单据已在其他时刻签发', 409)
        else:
            if draft['state'] == 'cancelled' or not changes['accepted']:
                raise Fault('DRAFT_NOT_PUBLISHABLE', '草稿已撤单或没有有效记录', 409)
            edition = ledger.append(channel, draft['base_revision'], effective, json.loads(draft['candidate']), ticket)
            ledger.transition(ticket, 'released', edition.revision)
        return {'ticket': ticket, 'channel': channel, 'state': 'released', 'edition': edition.stamp(), **changes}

    def rollback(self, ledger, ticket, body):
        channel = 'catalog'
        request = fingerprint(body)
        once = 'rollback/' + ticket
        existing = ledger.replay(once, request)
        if existing:
            return existing
        if ledger.draft(ticket):
            raise Fault('TICKET_CONFLICT', '此编号已用于草稿', 409)
        base = integer(body.get('base'), 'base', 2)
        target = integer(body.get('target'), 'target', 1)
        if target >= base:
            raise Fault('BAD_ROLLBACK', '应当指定更早的目录版本')
        effective = integer(body.get('effective'), 'effective')
        live = ledger.require_base(channel, base)
        historical = ledger.edition(channel, revision=target)
        if historical is None:
            raise Fault('UNKNOWN_REVISION', '未找到目标目录版本', 404)
        copy = restored(historical.data, live.data)
        edition = ledger.append(channel, base, effective, copy, 'restore/' + ticket, parent=target)
        result = {'ticket': ticket, 'channel': channel, 'state': 'released', 'edition': edition.stamp(),
                  'restored_from': target, 'index_delta': copy['index_delta']}
        ledger.operation(once, request, result)
        return result

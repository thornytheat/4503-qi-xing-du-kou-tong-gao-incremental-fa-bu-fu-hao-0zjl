import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

CHANNELS = ('catalog', 'dictionary', 'policy', 'signals')


class Fault(ValueError):
    def __init__(self, reason, message, status=422):
        super().__init__(message)
        self.reason = reason
        self.status = status


def canonical(obj):
    try:
        return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False)
    except (ValueError, TypeError) as cause:
        raise Fault('BAD_JSON', '记录无法转换为规范 JSON') from cause


def fingerprint(obj):
    return sha256(canonical(obj).encode()).hexdigest()


def integer(field, name, low=0, high=2**40):
    if isinstance(field, bool) or not isinstance(field, int) or field < low or field > high:
        raise Fault('BAD_FIELD', f'字段 {name} 应为 [{low}, {high}] 内的整数')
    return field


def string(field, name, size=120, empty=False):
    if isinstance(field, str) and len(field) <= size and (empty or field.strip()):
        return field.strip()
    raise Fault('BAD_FIELD', f'{name} 不是允许长度的文本')


def record(value):
    if isinstance(value, dict):
        return value
    raise Fault('BAD_RECORD', '需要带命名字段的 JSON 对象')


def sequence(value, name, maximum=400):
    if isinstance(value, list) and len(value) <= maximum:
        return value
    raise Fault('BAD_FIELD', f'{name} 超过 {maximum} 项或格式错误')


@dataclass(frozen=True, slots=True)
class Edition:
    channel: str
    revision: int
    effective: int
    digest: str
    data: dict

    def stamp(self):
        return dict(revision=self.revision, effective=self.effective, digest=self.digest)


@dataclass(frozen=True, slots=True)
class Projection:
    data: dict
    accepted: tuple
    rejected: tuple

    def line_items(self):
        return dict(accepted=list(self.accepted), rejected=list(self.rejected))


def amend_rows(current, operations, decode, *, tombstones=frozenset(), remove=True):
    rows = current.copy()
    applied = {}
    invalid = []
    for index, item in enumerate(sequence(operations, 'operations', 400), 1):
        key = None
        try:
            payload = record(item)
            key = string(payload.get('key'), 'key', 72)
            if key in applied:
                raise Fault('DUPLICATE_KEY', '同一事务只能修改该条目一次')
            action = payload.get('op', 'upsert')
            if action == 'retire' and remove:
                if rows.pop(key, None) is None:
                    raise Fault('MISSING_KEY', '撤单须指定已登记条目')
            elif action != 'upsert':
                raise Fault('BAD_OPERATION', '此登记册无法执行指定动作')
            elif key in tombstones:
                raise Fault('RETIRED_KEY', '该记录已撤销')
            else:
                rows[key] = decode(key, payload, rows.get(key))
            applied[key] = index
        except Fault as issue:
            invalid.append(dict(line=index, key=key, reason=issue.reason, message=str(issue)))
    return rows, tuple(applied), tuple(invalid)


SQL = '''
CREATE TABLE IF NOT EXISTS blobs(hash TEXT PRIMARY KEY, json_body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS catalog_feed (
    channel TEXT NOT NULL,
    revision INTEGER NOT NULL,
    effective INTEGER NOT NULL,
    digest TEXT NOT NULL REFERENCES blobs(hash),
    origin TEXT NOT NULL,
    parent_revision INTEGER,
    PRIMARY KEY(channel,revision),
    UNIQUE(channel,effective)
);
CREATE TABLE IF NOT EXISTS proposals (
    ticket TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    base_revision INTEGER NOT NULL,
    requested TEXT NOT NULL,
    candidate_hash TEXT NOT NULL REFERENCES blobs(hash),
    line_items TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'staged',
    release_revision INTEGER
);
CREATE TABLE IF NOT EXISTS commits (ticket TEXT PRIMARY KEY, request TEXT NOT NULL, outcome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decision_log (
    req TEXT PRIMARY KEY,
    audience TEXT NOT NULL,
    requested TEXT NOT NULL,
    live_fingerprint TEXT NOT NULL,
    output_hash TEXT NOT NULL REFERENCES blobs(hash),
    issued INTEGER NOT NULL
);
'''


class Database:
    def __init__(self, filename):
        self.path = Path(filename)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as ledger:
            ledger.conn.execute('PRAGMA journal_mode = WAL')
            ledger.conn.executescript(SQL)

    @contextmanager
    def transaction(self, *, write=False, read=False):
        conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys=ON')
            if write:
                conn.execute('BEGIN IMMEDIATE')
            elif read:
                conn.execute('BEGIN DEFERRED')
            with conn:
                yield Ledger(conn)
        finally:
            conn.close()


class Ledger:
    def __init__(self, conn):
        self.conn = conn

    def save_body(self, obj):
        body = canonical(obj)
        digest = sha256(body.encode()).hexdigest()
        self.conn.execute('INSERT OR IGNORE INTO blobs VALUES (?,?)', (digest, body))
        return digest

    def edition(self, channel, *, at=None, revision=None):
        prefix = ('SELECT feed.*,blobs.json_body FROM catalog_feed feed JOIN blobs ON feed.digest=blobs.hash '
                  'WHERE feed.channel=? ')
        if revision is not None:
            command, values = prefix + 'AND revision=?', (channel, revision)
        elif at is not None:
            command, values = prefix + 'AND effective<=? ORDER BY effective DESC LIMIT 1', (channel, at)
        else:
            command, values = prefix + 'ORDER BY revision DESC LIMIT 1', (channel,)
        matched = self.conn.execute(command, values).fetchone()
        if matched is None:
            return None
        return Edition(channel, matched['revision'], matched['effective'], matched['digest'], json.loads(matched['json_body']))

    def require_base(self, channel, expected):
        latest = self.edition(channel)
        verified = latest.revision if latest is not None else 0
        if expected != verified:
            raise Fault('REVISION_CONFLICT', f'{channel} 从第 {verified} 世代准备', 409)
        return latest

    def append(self, channel, expected, effective, payload, origin, *, parent=None):
        predecessor = self.require_base(channel, expected)
        if predecessor is not None and predecessor.effective >= effective:
            raise Fault('EFFECTIVE_ORDER', '生效时间应随世代递增', 409)
        revision = expected + 1
        stamp = self.save_body(payload)
        lineage = parent if parent is not None else expected or None
        self.conn.execute('INSERT INTO catalog_feed VALUES(?,?,?,?,?,?)', (channel, revision, effective, stamp, origin, lineage))
        return Edition(channel, revision, effective, stamp, payload)

    def draft(self, ticket):
        query = 'SELECT proposals.*,blobs.json_body candidate FROM proposals JOIN blobs ON candidate_hash=hash WHERE ticket=?'
        return self.conn.execute(query, (ticket,)).fetchone()

    def put_draft(self, ticket, channel, base, marker, projection):
        body = self.save_body(projection.data)
        self.conn.execute('INSERT INTO proposals(ticket,channel,base_revision,requested,candidate_hash,line_items) VALUES(?,?,?,?,?,?)',
                          (ticket, channel, base, marker, body, canonical(projection.line_items())))

    def transition(self, ticket, state, revision=None):
        self.conn.execute('UPDATE proposals SET state=?,release_revision=? WHERE ticket=? AND state=?', (state, revision, ticket, 'staged'))

    def replay(self, ticket, requested):
        existing = self.conn.execute('SELECT request,outcome FROM commits WHERE ticket=?', (ticket,)).fetchone()
        if existing and existing['request'] != requested:
            raise Fault('TICKET_CONFLICT', '相同编号已用于不同工作单', 409)
        return json.loads(existing['outcome']) if existing else None

    def operation(self, ticket, marker, output):
        self.conn.execute('INSERT INTO commits VALUES (?,?,?)', (ticket, marker, canonical(output)))

    def chronology(self, channel, limit=20):
        sql = 'SELECT revision,effective,digest,origin,parent_revision FROM catalog_feed WHERE channel=? ORDER BY revision DESC LIMIT ?'
        return [dict(meta) for meta in self.conn.execute(sql,(channel, limit))]

    def receipt(self, identifier):
        sql = 'SELECT decision_log.*,json_body body FROM decision_log JOIN blobs ON output_hash=hash WHERE req=?'
        return self.conn.execute(sql, (identifier,)).fetchone()

    def put_receipt(self, identifier, audience, request, live, body, clock):
        digest = self.save_body(body)
        self.conn.execute('INSERT INTO decision_log VALUES(?,?,?,?,?,?)', (identifier, audience, request, live, digest, clock))

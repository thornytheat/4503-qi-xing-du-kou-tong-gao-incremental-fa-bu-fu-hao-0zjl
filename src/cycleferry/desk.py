from dataclasses import dataclass
from time import time_ns

from .operations import Operations
from .settings import configuration, default_sample, read
from .storage import CHANNELS, Database, Fault, integer, record, string
from .boarding_rules.contracts import Reader
from .boarding_rules import service as access
from .river_queries import service as intake
from .route_postings.service import shortlist
from .deck_counts.service import derive
from .crossing_order.service import decide
from .dock_notice import service as journal


def wall_seconds():
    return time_ns()//1_000_000_000


@dataclass(frozen=True, slots=True)
class RevisionFrame:
    now: int
    channel: dict

    @classmethod
    def select(cls, publication, at):
        references = {section: publication.edition(section, at=at) for section in CHANNELS}
        unavailable = [label for label, value in references.items() if value is None]
        if unavailable:
            raise Fault('NO_ACTIVE_EDITION','还未签发的业务册：'+', '.join(unavailable),409)
        return cls(at,references)

    def view(self, section):
        return self.channel[section].data

    def stamp(self, actor, private):
        catalog, authority = self.view('catalog'), self.view('policy')
        scopes = access.live_window(catalog['rows'],authority,actor,self.now) if private else ''
        return journal.Binding.for_editions(self.channel,window=scopes)


def combine(active, history):
    published = dict(history.channel, policy=active.channel['policy'])
    effective = history.view('catalog')
    retired = set(active.view('catalog')['retired'])
    allowed = {code: row for code, row in effective['rows'].items() if code not in retired}
    return published, allowed


class SearchDesk:
    def __init__(self, db_path, clock=None):
        self.operations = configuration()
        self.registry = Database(db_path)
        self.editor = Operations(self.operations)
        self.utc_seconds = clock or wall_seconds

    def seed(self, file=None):
        fixture = read(default_sample() if file is None else file)
        with self.registry.transaction(write=True) as writer:
            return self.editor.seed(writer,fixture)

    def apply(self, operation, document):
        with self.registry.transaction(write=True) as writer:
            return self.editor.apply(writer,operation,document)

    def editions(self, channel=None):
        with self.registry.transaction(read=True) as reader:
            if channel is None:
                return {section: reader.chronology(section) for section in CHANNELS}
            if channel not in CHANNELS:
                raise Fault('UNKNOWN_CHANNEL','未找到指定登记册',404)
            return {channel:reader.chronology(channel)}

    def receipt(self, key, reader=Reader()):
        with self.registry.transaction(read=True) as ledger:
            current = RevisionFrame.select(ledger,self.utc_seconds())
            return journal.readback(ledger,key,reader,current.stamp(reader,self.operations['confidential']))

    def query(self, payload, reader=Reader()):
        raw = record(payload)
        token = journal.request_key(raw)
        with self.registry.transaction(write=True) as ledger:
            return self.decide(ledger,raw,reader,token)

    def decide(self, ledger, raw, reader, token):
        live = RevisionFrame.select(ledger,self.utc_seconds())
        private = self.operations['confidential']
        stamp = live.stamp(reader,private)
        as_of = integer(raw.get('at',live.now),'at')
        if as_of>live.now:
            raise Fault('FUTURE_QUERY','当前时钟无法读取请求版本')
        if (cached:=journal.retry(ledger,token,raw,reader,stamp)) is not None:
            return cached
        previous = raw.get('prior')
        if previous is not None:
            if not private:
                raise Fault('UNSUPPORTED_CONTEXT','该类请求不支持沿用上次语句')
            previous = string(previous,'prior',90)
        context, reason = journal.previous(ledger,previous,reader,stamp)
        frame = live if private or as_of==live.now else RevisionFrame.select(ledger,as_of)
        versions, rows = combine(live,frame)
        wanted = intake.prepare(dict(raw,at=frame.now),clock=live.now,dictionary=frame.view('dictionary'),
                                settings=self.operations,prior=context,prior_status=reason)
        permissions = access.restrict(rows,live.view('policy'),wanted,reader,live.now,confidential=private)
        pool = shortlist(frame.view('catalog'),permissions.valid,wanted,self.operations)
        values = derive(pool.ordered,frame.view('signals'),wanted,self.operations)
        schedule = decide(pool,wanted,values,self.operations,reader)
        report = journal.payload(token,wanted,versions,stamp,permissions,pool,values,schedule,self.operations)
        return journal.persist(ledger,token,raw,reader,stamp,report,live.now)

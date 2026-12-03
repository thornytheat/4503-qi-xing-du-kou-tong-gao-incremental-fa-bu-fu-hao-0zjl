from dataclasses import asdict, dataclass

from ..storage import Fault, integer, record, sequence, string
from ..textscan import normalize


@dataclass(frozen=True, slots=True)
class Card:
    key: str
    title: str
    content: str
    aliases: tuple[str, ...]
    region: str
    family: str
    source: str
    starts: int
    ends: int
    roles: tuple[str, ...]
    attrs: dict

    @classmethod
    def decode(cls, key, raw, fields):
        start = integer(raw.get('starts'), 'starts')
        end = integer(raw.get('ends'), 'ends')
        if start >= end:
            raise Fault('EMPTY_WINDOW', '目录条目须有独立的开始与结束时刻')
        aliases = sequence(raw.get('aliases', []), 'aliases', 26)
        roles = sequence(raw.get('roles', ['public']), 'roles', 12)
        if not roles:
            raise Fault('EMPTY_AUDIENCE', '条目须明确声明公开或允许的身份')
        return cls(key, string(raw.get('title'), 'title', 145),
                   string(raw.get('content'), 'content', 6400),
                   tuple(dict.fromkeys(string(alias, 'alias', 85) for alias in aliases)),
                   normalize(string(raw.get('region'), 'region', 65)),
                   normalize(string(raw.get('family'), 'family', 65)),
                   normalize(string(raw.get('source'), 'source', 65)), start, end,
                   tuple(sorted({normalize(string(role, 'role', 40)) for role in roles})),
                   SailingPermit.from_wire(raw.get('attrs'), fields).to_wire())

    def as_entry(self):
        result = asdict(self)
        result['aliases'] = list(result['aliases'])
        result['roles'] = list(result['roles'])
        return result


@dataclass(frozen=True, slots=True)
class SailingPermit:
    line: str
    vessel: str
    depart: int
    cutoff: int
    dock: str
    landing: str
    bikes: tuple[str, ...]
    capacity: int
    standing: int
    ramp_metres: int
    ramp_mm: int

    @classmethod
    def from_wire(cls, row, spec):
        fields = record(row)
        unknown = fields.keys() - spec.keys()
        if unknown:
            raise Fault('UNKNOWN_ATTRIBUTE', '含有该业务登记册未声明的字段：' + ', '.join(sorted(unknown)))
        return cls(
            line=normalize(string(fields.get('line'), 'line', 92)),
            vessel=normalize(string(fields.get('vessel'), 'vessel', 92)),
            depart=integer(fields.get('depart'), 'depart', spec['depart']['min'], spec['depart']['max']),
            cutoff=integer(fields.get('cutoff'), 'cutoff', spec['cutoff']['min'], spec['cutoff']['max']),
            dock=normalize(string(fields.get('dock'), 'dock', 92)),
            landing=normalize(string(fields.get('landing'), 'landing', 92)),
            bikes=normalized_set(fields.get('bikes'), 'bikes'),
            capacity=integer(fields.get('capacity'), 'capacity', spec['capacity']['min'], spec['capacity']['max']),
            standing=integer(fields.get('standing'), 'standing', spec['standing']['min'], spec['standing']['max']),
            ramp_metres=integer(fields.get('ramp_metres'), 'ramp_metres', spec['ramp_metres']['min'], spec['ramp_metres']['max']),
            ramp_mm=integer(fields.get('ramp_mm'), 'ramp_mm', spec['ramp_mm']['min'], spec['ramp_mm']['max']),
        )

    def to_wire(self):
        return {
            'line': self.line,
            'vessel': self.vessel,
            'depart': self.depart,
            'cutoff': self.cutoff,
            'dock': self.dock,
            'landing': self.landing,
            'bikes': list(self.bikes),
            'capacity': self.capacity,
            'standing': self.standing,
            'ramp_metres': self.ramp_metres,
            'ramp_mm': self.ramp_mm,
        }


def normalized_set(values, label):
    allowed = {normalize(string(item, label, 85)) for item in sequence(values, label, 16)}
    return tuple(sorted(allowed))

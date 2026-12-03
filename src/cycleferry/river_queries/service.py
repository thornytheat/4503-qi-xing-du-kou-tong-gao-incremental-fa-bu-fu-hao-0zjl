from types import MappingProxyType


from ..storage import Fault, Projection, amend_rows, integer, record, string
from ..textscan import normalize, tokens
from .contracts import Demand, interpret_filters, parse_window
from .phrases import encode_gloss, reject_cycles, rewrite


def refine(raw, rewritten, facets, prior):
    required = dict(facets)
    if '载物' in raw or '货架' in raw:
        required.setdefault('bike_type', 'cargo')
    elif '折叠' in raw:
        required.setdefault('bike_type', 'folding')
    return required, ('渡船',) if '过江' in rewritten else ()


def amendments(current, operations):
    earlier = current.get('rows', {})
    if len(earlier) + len(operations) > 180:
        raise Fault('DICTIONARY_BUDGET', '此服务最多维护 180 条词典索引')
    rows, accepted, rejected = amend_rows(earlier, operations, encode_gloss)
    if reject_cycles(rows):
        raise Fault('REWRITE_CYCLE', '同一业务时窗内存在正向替代环')
    return Projection({'rows': rows}, accepted, rejected)


def prepare(payload, *, clock, dictionary, settings, prior=None, prior_status='none'):
    source = record(payload)
    phrase = string(source.get('text'), 'text', 420)
    place = normalize(string(source.get('region', ''), 'region', empty=True))
    purpose = normalize(string(source.get('intent', settings['intent']), 'intent', 32))
    epoch = integer(source.get('at', clock), 'at')
    start, stop = parse_window(source, epoch, purpose)
    filters = interpret_filters(source.get('filters', {}), settings['filters'])
    rewritten, changes = rewrite(phrase, dictionary.get('rows', {}), place, purpose, epoch,
                                 preserve_literal=settings.get('literal_names', False))
    filters, raw_words = refine(phrase, rewritten, filters, prior)
    query = tuple(dict.fromkeys((*tokens(rewritten), *raw_words)))[:90]
    if not query:
        raise Fault('EMPTY_QUERY', '缺少可识别的规格或俗名')
    return Demand(phrase, rewritten, query, changes, place, purpose, epoch, start, stop,
                  integer(source.get('limit', 5), 'limit', 1, 20), MappingProxyType(filters), prior_status)

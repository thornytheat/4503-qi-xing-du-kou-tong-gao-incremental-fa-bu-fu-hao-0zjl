from collections import Counter
from dataclasses import dataclass
from itertools import chain

from ..textscan import scan, tokens


@dataclass(frozen=True)
class Deltas:
    removed_terms: int
    added_terms: int
    changed_entries: int

    def summary(self):
        return vars(self).copy()


def weighted_words(card):
    contents = [card['title'], ' '.join(card['aliases']), card['region'], card['family'], card['content']]
    parts = [tokens(text) for text in contents[:-1]]
    inventory = Counter(piece.term for piece in scan(contents[-1]))
    for word in inventory:
        inventory[word] = min(inventory[word], 4)
    for weight, group in zip((4, 3, 1, 1), parts):
        inventory.update({word: weight for word in group})
    return inventory


def revise(old, before, after, touched):
    changed_terms, local = set(), {}
    for identifier in sorted(touched):
        baselines = weighted_words(before[identifier]) if identifier in before else {}
        updated = weighted_words(after[identifier]) if identifier in after else {}
        for term in set(chain(baselines, updated)):
            if term not in local:
                local[term] = dict(old.get(term, {}))
            if term in updated:
                local[term][identifier] = updated[term]
            else:
                local[term].pop(identifier, None)
            changed_terms.add(term)
    add = sum(bool(local[term]) and term not in old for term in local)
    removed = sum(not local[term] and term in old for term in changed_terms)
    result = {term: refs for term, refs in old.items() if term not in local}
    result.update({term: refs for term, refs in local.items() if refs})
    return result, Deltas(removed, add, len(touched))


def overlap(one, two):
    if one['ends'] <= two['starts']:
        return False
    return one['starts'] < two['ends']

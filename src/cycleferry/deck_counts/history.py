from collections import defaultdict

from .contracts import Observation


class History:
    def __init__(self, snapshot, as_of):
        self.accepted = defaultdict(list)
        self.newer_or_late = set()
        for source in snapshot.get('rows', {}).values():
            if source['sampled'] <= as_of and source['arrived'] <= as_of:
                event = Observation(**source)
                self.accepted[event.subject].append(event)
            else:
                self.newer_or_late.add(source['subject'])
        for events in self.accepted.values():
            events.sort(key=lambda event: (-event.sampled, -event.arrived, event.key))

    def available(self, subject):
        return self.accepted.get(subject, ())

    def past(self, subject, horizon):
        return [event for event in self.available(subject) if event.sampled >= horizon]

    def missing_reason(self, subject):
        if self.accepted.get(subject):
            return 'SIGNAL_EXPIRED'
        if subject in self.newer_or_late:
            return 'SIGNAL_NOT_YET_ARRIVED'
        return 'SIGNAL_MISSING'

    def coverage(self, subjects, horizon):
        valid, ignored = [], []
        for subject in subjects:
            if self.past(subject, horizon):
                valid.append(subject)
            else:
                ignored.append(subject)
        return valid, ignored

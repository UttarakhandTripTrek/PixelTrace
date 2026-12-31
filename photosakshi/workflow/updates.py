"""Wake dashboard subscribers when workflow state changes."""

from threading import Condition


class Updates:
    def __init__(self):
        self.condition = Condition()
        self.sequence = 0
        self.revisions = {}

    def publish(self, channel):
        with self.condition:
            self.sequence += 1
            self.revisions[channel] = self.sequence
            self.condition.notify_all()

    def cursor(self):
        with self.condition:
            return self.sequence

    def wait(self, cursor, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.sequence > cursor, timeout)
            channels = [name for name, sequence in self.revisions.items() if sequence > cursor]
            return self.sequence, channels

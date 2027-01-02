"""Tells Kafka about every new assignment.

It would be simple to do that right after writing one into the log. But if the program
stops between the two, or Kafka is down, nobody would ever hear of that assignment. So the
log itself is the list of what still has to be sent (``published_at is null``), and this
thread works through it once a second. Without Kafka the list just grows, and whoever asks
for a group notices nothing.

If the program stops after sending and before writing that down, it sends the assignment
again. So readers have to expect the same one twice.
"""
from __future__ import annotations

import logging
import threading

import kafka_io
from assignment_service.log import AssignmentLog
from assignment_service.models import Assignment

_EVERY_S = 1.0
_AFTER_A_PROBLEM_S = 10.0
_BATCH = 1_000
_TIMEOUT_S = 5

_logger = logging.getLogger(__name__)


class Publisher(threading.Thread):
    """Use it in a ``with`` block, which starts and stops it."""

    def __init__(self, log: AssignmentLog) -> None:
        super().__init__(name="assignments to Kafka", daemon=True)
        self._log = log
        self._stop_now = threading.Event()

    def __enter__(self) -> Publisher:
        self.start()
        return self

    def __exit__(self, *_) -> None:
        self._stop_now.set()
        self.join()

    def run(self) -> None:
        pause = 0.0
        while not self._stop_now.wait(pause):
            pause = _EVERY_S
            try:
                if kafka_io.is_up():
                    self.publish()
            except Exception as e:          # whatever it was: nothing is lost, and this has to go on
                _logger.warning("Assignments are still waiting to be sent to Kafka: %s", e)
                pause = _AFTER_A_PROBLEM_S

    def publish(self) -> None:
        """Send everything that is waiting."""
        sender = None

        def send(assignments: list[Assignment]) -> None:
            nonlocal sender
            sender = sender or kafka_io.Sender(_TIMEOUT_S)
            for a in assignments:
                sender.send(kafka_io.ASSIGNMENTS, a.user_id, a.model_dump_json())
            sender.flush()

        while self._log.publish(send, _BATCH) == _BATCH:
            pass

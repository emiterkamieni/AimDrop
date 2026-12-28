"""Startup retries, exercised with real short-lived helper processes."""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid

from receiver.native import NativeReceiver, start_receiver
from tests.test_buffered_flow import Worker

# Fails like a helper whose macOS service is not up yet, then behaves normally.
HELPER = '''#!{python}
import json, pathlib, sys
runs = pathlib.Path(__file__).with_name("runs")
count = int(runs.read_text()) + 1 if runs.exists() else 1
runs.write_text(str(count))
if count <= {failures}:
    print(json.dumps(dict(event="error", message="not ready", **{extra})), flush=True)
    sys.exit(1)
print(json.dumps(dict(event="ready", name="Test", avatar_digest="0" * 64)), flush=True)
sys.stdin.read()
'''


class NativeStartupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="airfrajer-native-startup-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.events = []
        self.attempts = []
        self.stopped = threading.Event()

    def helper(self, failures, extra=dict(retryable=True)):
        path = self.root / "helper"
        path.write_text(HELPER.format(python=sys.executable, failures=failures, extra=extra))
        path.chmod(0o755)
        return path

    def emit(self, kind, **fields):
        self.events.append(dict(event=kind, **fields))

    def start(self, failures, delays, **helper):
        path = self.helper(failures, **helper)

        def create():
            native = NativeReceiver(path, self.root / "artwork", self.root, "Test", 1234, self.emit, self.stopped)
            self.attempts.append(native)
            self.addCleanup(native.close)
            return native
        return start_receiver(create, self.emit, self.stopped, delays)

    def test_recovers_when_the_system_service_becomes_available(self):
        native = self.start(failures=2, delays=(0.01, 0.01, 0.01))
        self.assertEqual(native.ready_fields["name"], "Test")
        self.assertIsNone(native.process.poll())
        self.assertEqual(self.events, [dict(event="startup_retry")] * 2)
        self.assertFalse(self.stopped.is_set())
        self.assertTrue(all(attempt.process.poll() is not None for attempt in self.attempts[:-1]))

    def test_reports_the_failure_after_the_last_attempt(self):
        with self.assertRaises(RuntimeError):
            self.start(failures=99, delays=(0.01, 0.01))
        self.assertEqual(len(self.attempts), 3)
        self.assertTrue(all(attempt.process.poll() is not None for attempt in self.attempts))

    def test_invalid_configuration_is_reported_without_retrying(self):
        with self.assertRaises(RuntimeError):
            self.start(failures=99, delays=(0.01, 0.01), extra={})
        self.assertEqual((self.events, len(self.attempts)), ([], 1))

    def test_quitting_interrupts_the_wait_between_attempts(self):
        def stop_on_retry(kind, **fields):
            self.events.append(kind)
            self.stopped.set()
        self.emit = stop_on_retry
        self.assertIsNone(self.start(failures=99, delays=(30,)))
        self.assertEqual((self.events, len(self.attempts)), (["startup_retry"], 1))

    def test_helper_loss_after_startup_is_still_fatal(self):
        native = self.start(failures=0, delays=())
        native.process.kill()
        self.assertTrue(self.stopped.wait(5))
        native.reader.join(timeout=2)
        self.assertEqual([(event["event"], event.get("fatal")) for event in self.events], [("error", True)])

    def test_worker_becomes_ready_after_a_failed_helper_start(self):
        path = str(self.helper(failures=1))
        setup = """
from receiver import main, native
sys.argv += ["--native-helper", %r, "--native-artwork", %r]
main.start_receiver = lambda *args: native.start_receiver(*args, delays=(0.01,))
""" % (path, path)
        with (self.root / "worker.log").open("w") as log:
            worker = Worker(self.root / "state", log, setup=setup)  # Raises on any error event.
            worker.close()
        self.assertEqual(worker.process.returncode, 0)
        self.assertEqual([event["event"] for event in worker.observed][:2], ["startup_retry", "ready"])

    def test_update_can_shut_the_worker_down_while_the_helper_is_starting(self):
        class StartingWorker(Worker):
            def event(self, kind):  # The constructor waits for ready, which never comes here.
                return dict(super().event("startup_retry"), port=None) if kind == "ready" else super().event(kind)

        path = str(self.helper(failures=99))
        setup = """
from receiver import main, native
sys.argv += ["--native-helper", %r, "--native-artwork", %r]
main.start_receiver = lambda *args: native.start_receiver(*args, delays=(30,))
""" % (path, path)
        request = str(uuid.uuid4())
        with (self.root / "worker.log").open("w") as log:
            worker = StartingWorker(self.root / "state", log, setup=setup)
            self.addCleanup(worker.close)
            worker.command(dict(command="prepare_update", request_id=request))
            self.assertIs(worker.event("update_status")["idle"], True)
            worker.command(dict(command="shutdown_when_idle", request_id=request))
            self.assertEqual(worker.event("shutdown_complete")["request_id"], request)
            self.assertEqual(worker.process.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()

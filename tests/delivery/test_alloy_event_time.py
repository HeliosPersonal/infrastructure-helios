"""Event time of pod logs: `time` (pino) wins, `timestamp` (observability standard) is the fallback.

The stages are cut out of `loki.process "pod_logs"` in alloy-values.yaml and run in the pinned
Alloy image against sample log lines; the OTel debug exporter prints each record's Timestamp.
"""
import datetime
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import uuid

from docker_gate import require_docker

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(TESTS_DIR))
VALUES_PATH = os.path.join(REPO_ROOT, "terraform", "values", "alloy-values.yaml")
IMAGE = "grafana/alloy:v1.22.0"
RUN_SECONDS = 15

BLOCK_MARKER = 'loki.process "pod_logs" {'
START_MARKER = "stage.json {"
END_MARKER = "forward_to = [loki.process.candidate_pod_logs.receiver]"

SAMPLE = "\n".join([
    '{"level":"info","time":"2026-12-19T10:00:00.123Z","module":"auth","msg":"pino"}',
    '{"timestamp":"2026-12-19T11:00:00.456Z","level":"warn","message":"contract","service.name":"x"}',
    "plain text banner without json",
    '{"time":"2026-12-19T12:00:00.000Z","timestamp":"2026-12-19T13:00:00.000Z","level":"info","message":"both"}',
]) + "\n"


def event_time_stages():
    """The extract, template, label and timestamp stages of the pod_logs pipeline."""
    with open(VALUES_PATH, encoding="utf-8") as fh:
        text = fh.read()
    start = text.index(START_MARKER, text.index(BLOCK_MARKER))
    end = text.index(END_MARKER, start)
    return text[start:end]


class EventTimeStaticTests(unittest.TestCase):

    def test_stages_read_both_time_and_timestamp(self):
        stages = event_time_stages()
        self.assertRegex(stages, r'timestamp\s*=\s*"timestamp"',
                         "stage.json must extract the standard `timestamp` field")
        self.assertIn("stage.template", stages, "a template stage must fall back from `time` to `timestamp`")
        self.assertLess(stages.index("stage.template"), stages.index("stage.timestamp"),
                        "the fallback must run before stage.timestamp reads `time`")


class EventTimeRuntimeTests(unittest.TestCase):

    def test_event_time_per_line(self):
        require_docker(self)
        tmpdir = tempfile.mkdtemp(prefix="alloy-event-time-")
        self.addCleanup(shutil.rmtree, tmpdir, True)
        with open(os.path.join(tmpdir, "logs.txt"), "w", encoding="utf-8") as fh:
            fh.write(SAMPLE)
        config = """
local.file_match "t" {
  path_targets = [{"__path__" = "/work/logs.txt", "app" = "t"}]
}
loki.source.file "t" {
  targets    = local.file_match.t.targets
  forward_to = [loki.process.pod_logs.receiver]
}
loki.process "pod_logs" {
%s
  forward_to = [otelcol.receiver.loki.t.receiver]
}
otelcol.receiver.loki "t" {
  output { logs = [otelcol.exporter.debug.t.input] }
}
otelcol.exporter.debug "t" {
  verbosity = "detailed"
}
""" % event_time_stages()
        with open(os.path.join(tmpdir, "config.alloy"), "w", encoding="utf-8") as fh:
            fh.write(config)
        name = "alloy-event-time-" + uuid.uuid4().hex[:8]
        argv = ["docker", "run", "--rm", "--name", name, "-v", "%s:/work:ro" % tmpdir,
                IMAGE, "run", "--stability.level=experimental", "--storage.path=/tmp/alloy",
                "/work/config.alloy"]
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            output, _ = proc.communicate(timeout=RUN_SECONDS)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "stop", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            output, _ = proc.communicate(timeout=30)
        text = output.decode("utf-8", "replace").replace("\\n", "\n")
        records = {}
        for block in text.split("LogRecord #")[1:]:
            ts = re.search(r"\nTimestamp: ([^\n]+)", block)
            body = re.search(r"Body: Str\(([^\n]*)\)", block)
            if ts and body:
                records[body.group(1)] = ts.group(1)
        self.assertEqual(len(records), 4, "expected four log records, got:\n%s" % text[-3000:])

        def timestamp_of(fragment):
            matches = [t for b, t in records.items() if fragment in b]
            self.assertEqual(len(matches), 1, fragment)
            return matches[0]

        self.assertTrue(timestamp_of("pino").startswith("2026-12-19 10:00:00.123"))
        self.assertTrue(timestamp_of("contract").startswith("2026-12-19 11:00:00.456"),
                        "`timestamp` must become the event time when `time` is absent")
        self.assertTrue(timestamp_of("both").startswith("2026-12-19 12:00:00"), "`time` wins over `timestamp`")
        collected = datetime.datetime.strptime(timestamp_of("plain text")[:19], "%Y-%m-%d %H:%M:%S")
        age = abs((datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - collected).total_seconds())
        self.assertLess(age, 300, "a non-JSON line keeps the collection time")


if __name__ == "__main__":
    unittest.main()

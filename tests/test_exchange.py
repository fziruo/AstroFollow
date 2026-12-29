"""Exercise the public wire format with a genuine external client and no scheduler."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Timer
import unittest

from astrofollow import recorded, replay, verify
from astrofollow.__main__ import main
from astrofollow.exchange import exchange, parse, read

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "examples"
SCENE = SAMPLES / "survey.json"
ANSWERS = SAMPLES / "first.jsonl"


def commands():
    return [parse(row) for row in ANSWERS.read_text(encoding="utf-8").splitlines()]


def cli(*argv):
    err, out = io.StringIO(), io.StringIO()
    with redirect_stderr(err), redirect_stdout(out):
        code = main(list(map(str, argv)))
    return code, out.getvalue(), err.getvalue()


class ExchangeTests(unittest.TestCase):
    def test_strict_json(self):
        for raw in ('{"a":0,"a":1}', '{"a":{"x":1,"x":2}}', '{"n":1e400}',
                    '{"n":NaN}', '{"n":-Infinity}', '[]', 'null', '', '{}{}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                parse(raw)

    def test_stream_requires_one_reply_per_view(self):
        output = io.StringIO()
        with self.assertRaisesRegex(ValueError, "missing reply"):
            exchange(read(SCENE), io.StringIO(), output)
        view = parse(output.getvalue())
        self.assertEqual(view["decision_id"], "1@0")
        self.assertEqual(view["schema"], "astrofollow.view/v1")
        self.assertEqual([r["id"] for r in view["requests"]], ["BURST"])

    def test_external_client_reads_each_view_before_answering(self):
        with TemporaryDirectory() as folder:
            destination = Path(folder) / "result.json"
            cmd = [sys.executable, "-B", "-S", "-m", "astrofollow", "run", str(SCENE),
                   "--interactive", "-o", str(destination)]
            with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, encoding="utf-8") as proc:
                timer = Timer(30, proc.kill)
                timer.start()
                try:
                    for reply in commands():
                        view = parse(proc.stdout.readline())
                        self.assertEqual(view["decision_id"], reply["decision_id"])
                        self.assertEqual(view["run_id"], reply["run_id"])
                        self.assertTrue(set(reply["select"]) <= {x["id"] for x in view["options"]})
                        proc.stdin.write(json.dumps(reply) + "\n")
                        proc.stdin.flush()
                    last = parse(proc.stdout.readline())  # The client has not sent EOF.
                    self.assertEqual(last["type"], "result")
                    self.assertEqual(proc.wait(timeout=10), 0)
                    self.assertEqual(proc.stderr.read(), "")
                    self.assertEqual(proc.stdout.read(), "")
                finally:
                    timer.cancel()
                    if proc.poll() is None:
                        proc.kill()
            result = read(destination)
            self.assertEqual(result, last["result"])
            self.assertEqual(result, replay(read(SCENE), commands()))
            self.assertTrue(verify(read(SCENE), result)["replay"])

    def test_export_verify_and_tamper(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "nested" / "result.json"
            self.assertEqual(cli("run", SCENE, "--replay", ANSWERS, "-o", path), (0, "", ""))
            for check in ("audit", "verify"):
                code, text, err = cli(check, SCENE, path)
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(parse(text)["ok"])
            self.assertEqual(parse(cli("metrics", SCENE, path)[1])["on_time"], 3)
            full = read(path)
            export = cli("extract", SCENE, path)[1]
            self.assertEqual([parse(row) for row in export.splitlines()], list(recorded(full)))
            full["products"][0]["sent_kb"] += 1
            path.write_text(json.dumps(full), encoding="utf-8")
            for check in ("audit", "verify", "metrics", "extract"):
                code, text, err = cli(check, SCENE, path)
                self.assertEqual((code, text), (1, ""))
                self.assertIn("AstroFollow", err)

    def test_failed_run_preserves_input_and_previous_output(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "snapshot.json"
            data = SCENE.read_bytes()
            path.write_bytes(data)
            self.assertEqual(cli("validate", path, "-o", path)[0], 1)
            self.assertEqual(path.read_bytes(), data)
            bad = path.with_suffix(".jsonl")
            bad.write_text('{"select":[]}\n', encoding="utf-8")
            self.assertEqual(cli("run", SCENE, "--replay", bad, "-o", path)[0], 1)
            self.assertEqual(path.read_bytes(), data)

    def test_prepared_orbit_is_usable_without_dependencies(self):
        scene = read(SAMPLES / "orbit-prepared.json")
        data = (SAMPLES / "orbit.jsonl").read_text(encoding="utf-8")
        result = replay(scene, map(parse, data.splitlines()))
        self.assertEqual([p["delivered_ms"] for p in result["products"]], [65000, 100000])
        self.assertTrue(verify(scene, result)["ok"])


if __name__ == "__main__":
    unittest.main()

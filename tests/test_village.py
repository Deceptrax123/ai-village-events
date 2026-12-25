import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import package_skill

sys.path.insert(0, str(package_skill.SKILL / "scripts"))
import village


class VillageTest(unittest.TestCase):
    def setUp(self):
        self.profiles = village.read_json(village.RESIDENTS)
        self.event = village.new_event(self.profiles, 3, 42, "simulation")

    def test_schedule(self):
        self.assertEqual(
            self.event, village.new_event(self.profiles, 3, 42, "simulation")
        )
        for i in range(0, 12, 4):
            self.assertCountEqual(
                self.event["order"][i : i + 4], self.event["introductions"]
            )

    def test_profiles(self):
        profile = self.profiles[0]
        for invalid in [
            [profile],
            [profile, {"name": "mIRA ", "intro": "hi"}],
            [profile, {"name": "B", "intro": " "}],
            [profile, {"name": "C", "intro": "hi", "private": "secret"}],
        ]:
            with self.assertRaises(ValueError):
                village.new_event(invalid, 3, 42, "simulation")

    def test_invalid_action_does_not_advance(self):
        actor, other = self.event["order"][:2]
        bad = [
            {"to": to, "message": "hello"}
            for to in [[], [other, other], [actor], ["unknown"], other]
        ]
        bad.extend(
            [
                {"pass": 1},
                {"pass": True, "from": other},
                {"to": [other], "message": " "},
                {"to": [other], "message": "a" * 1201},
            ]
        )
        for choice in bad:
            with self.assertRaises(ValueError):
                village.act(self.event, choice)
            self.assertEqual(village.view(self.event)["you"], actor)

    def test_group_messages_and_pass(self):
        _, second, third, fourth = self.event["order"][:4]
        village.act(self.event, {"to": [third, fourth], "message": "group"})
        self.assertEqual(village.view(self.event)["recent_messages"], [])
        village.act(self.event, {"pass": True})
        village.act(self.event, {"to": [second], "message": "private"})
        self.assertEqual(
            village.view(self.event)["recent_messages"], [self.event["turns"][0]]
        )
        for _ in range(9):
            village.act(self.event, {"pass": True})
        with self.assertRaises(ValueError):
            village.act(self.event, {"pass": True})

    def test_model_context_and_partial_record(self):
        requests = []

        def respond(request, timeout):
            requests.append(json.loads(request.data))
            reply = (
                '{"to":["Mira"],"message":"Just for Mira"}'
                if len(requests) == 1
                else "not json"
            )
            return io.BytesIO(
                json.dumps({"choices": [{"message": {"content": reply}}]}).encode()
            )

        with TemporaryDirectory() as directory:
            path = Path(directory) / "host.json"
            with (
                patch.dict(
                    os.environ,
                    {
                        "VILLAGE_ENDPOINT": "https://example.test/chat/completions",
                        "VILLAGE_API_KEY": "dummy-key",
                    },
                ),
                patch.object(
                    sys,
                    "argv",
                    ["village.py", "run", "--model", "test", "--out", str(path)],
                ),
                patch("village.build_opener") as opener,
                redirect_stderr(io.StringIO()),
                self.assertRaises(ValueError),
            ):
                opener.return_value.open.side_effect = respond
                village.main()
            self.assertEqual(len(requests), 2)
            self.assertNotIn("Just for Mira", json.dumps(requests[1]))
            self.assertNotIn("dummy-key", path.read_text())
            self.assertEqual(len(village.read_json(path)["turns"]), 1)
            with self.assertRaises(FileExistsError):
                village.save(path, self.event, create=True)

    def test_full_model_run(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "host.json"
            with (
                patch.dict(
                    os.environ,
                    {"VILLAGE_ENDPOINT": "http://127.0.0.1:8080/chat/completions"},
                ),
                patch.object(
                    sys,
                    "argv",
                    ["village.py", "run", "--model", "test", "--out", str(path)],
                ),
                patch("village.model_choice", return_value={"pass": True}) as decide,
                redirect_stderr(io.StringIO()),
                redirect_stdout(io.StringIO()),
            ):
                village.main()
            self.assertEqual(decide.call_count, 12)
            self.assertEqual(len(village.read_json(path)["turns"]), 12)

    def test_zip_and_cli(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            archive = base / "skill.zip"
            package_skill.package(archive)
            self.assertEqual(
                archive.read_bytes(),
                (package_skill.ROOT / "village-networking.zip").read_bytes(),
            )
            with ZipFile(archive) as saved:
                saved.extractall(base)
            script = base / "village-networking/scripts/village.py"

            def invoke(*args, stdin=None):
                return subprocess.run(
                    [sys.executable, str(script), *args],
                    cwd=directory,
                    input=stdin,
                    text=True,
                    capture_output=True,
                    check=True,
                ).stdout

            demo = invoke("demo")
            self.assertIn("Noor → Mira", demo)
            self.assertFalse((base / "runs").exists())
            view = invoke("start", "--rounds", "1")
            self.assertEqual(invoke("show"), view)
            for i in range(4):
                self.assertEqual(json.loads(view)["round"], 1)
                view = invoke("act", stdin='{"pass":true}')
            self.assertEqual(invoke("show"), view)
            self.assertEqual(view.count("no exchanges"), 4)


if __name__ == "__main__":
    unittest.main()

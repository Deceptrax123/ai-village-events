"""Exercise the actual Zugrama import, room, context, retrieval and reflection code."""

import json
import os
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile

import package_skill

sys.path.insert(0, str(package_skill.SKILL / "scripts"))
import village
from residency import server
from residency.agent_tools import AgentTools
from residency.cohort import LiveCohort
from residency.config import Settings
from residency.local_mem0 import AgentMem0, LocalMemoryClient
from residency.server import ResidencyServer
from residency.sleep_cycle import CATEGORIES, SleepCycle, validate_reflection
from residency.store import AppError
from scripts.check_sandbox import ScriptedGateway
from village import providers


def profiles(count):
    template = json.loads((village.ROOT / "assets/residents.json").read_text())[0]
    result = []
    for i in range(count):
        person = deepcopy(template)
        person["identity"]["name"] = f"Resident {i + 1}"
        result.append(person)
    return result


class ReleaseTest(unittest.TestCase):
    def test_approved_profiles_only(self):
        for count in (1, 51):
            with self.assertRaises(ValueError):
                village.prepare(profiles(count), "10", "1")
        for invalid in [
            {
                "identity": {
                    "name": "New",
                    "introduction": "Hi",
                    "political_standing": "unsolicited",
                }
            },
            {"memory": {"capture_conversations": "yes"}},
            {"raw_notes": "never sent"},
            {"identity": {"name": "resident 1", "introduction": "duplicate"}},
        ]:
            people = profiles(2)
            people[1].update(invalid)
            with self.assertRaises(ValueError):
                village.prepare(people, "10", "1")
        with self.assertRaises(ValueError):
            village.prepare(profiles(2), "1", "2")

    def test_legacy_intro_does_not_opt_in(self):
        items = village.prepare(
            [{"name": "Dev", "intro": "I draw."}, profiles(1)[0]], "10", "1"
        )
        for field in ("capture_conversations", "recall_enabled", "network_context"):
            self.assertFalse(items[0]["memory"][field])
            self.assertTrue(items[1]["memory"][field])

    def test_event_validation(self):
        event = village.EVENTS["templates"]["workshop"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "event.json"
            for invalid in [
                [],
                {**event, "name": "A\nB"},
                {**event, "brief": " "},
                {**event, "setting": False},
                {**event, "question": "x" * 501},
                {**event, "memory": {"network_context": True}},
                {**event, "join_code": "should never be included"},
                {**event, "model": "a different model"},
                village.EVENTS["templates"]["custom"],
            ]:
                path.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    village.read_event(path)
            path.write_text(json.dumps(event))
            with self.assertRaises(ValueError):
                village.setup(event_path=path)
            for run in ("", "../old", "group/b", ".data", "-flag", "a" * 49):
                with self.assertRaises(ValueError):
                    village.run_directory(run)

    def test_provider_selection_and_discovery(self):
        self.assertEqual(providers.models("hermes"), ["gpt-6.1-sol", "gpt-5.6-terra"])
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(urllib.request.OpenerDirector, "open") as remote,
        ):
            for provider in ("openai", "anthropic", "gemini", "openrouter"):
                with self.assertRaisesRegex(ValueError, "API_KEY"):
                    providers.models(provider)
            remote.assert_not_called()
        with patch.object(
            providers,
            "request",
            side_effect=[
                {"data": [{"id": "claude-a"}], "last_id": "claude-a", "has_more": True},
                {"data": [{"id": "claude-b"}], "has_more": False},
            ],
        ) as remote:
            self.assertEqual(providers.models("anthropic"), ["claude-a", "claude-b"])
            self.assertEqual(
                remote.call_args.args, ("anthropic", "/models?after_id=claude-a")
            )
        with patch.object(
            providers, "request", return_value={"data": [{"id": "models/gemini-test"}]}
        ) as remote:
            self.assertEqual(providers.models("gemini"), ["gemini-test"])
            with self.assertRaisesRegex(AppError, "not listed"):
                providers.ResidentGateway("gemini", "other", ["1", "2"]).check()
            self.assertTrue(
                all(
                    call.args == ("gemini", "/models") for call in remote.call_args_list
                )
            )
        for provider, model in (
            ("unlisted", "test"),
            ("hermes", "other"),
            ("openai", None),
            ("openai", "a --run b"),
            ("openai", "sk-not-a-model"),
            ("openrouter", "openrouter/auto"),
        ):
            with self.assertRaises(ValueError):
                providers.selection(provider, model)
        for rate in (None, "0", "-1", "NaN", "1e22", "1.2000001", "", False):
            with self.assertRaises(ValueError):
                providers.rates("openai", rate, "1")
        with self.assertRaises(ValueError):
            providers.rates("hermes", "1", "2")
        self.assertEqual(providers.rates("ollama", None, None), ["2", "10"])

    def test_direct_gateway_limits_and_replays(self):
        gateway = providers.ResidentGateway("openai", "first", ["0.5", "2"])
        payload = {
            "model": "first",
            "messages": [
                {"role": "system", "content": "test"},
                {"role": "user", "content": "{}"},
            ],
        }
        path = "/v1/chat/completions"
        headers = {"Idempotency-Key": "one"}
        with patch.object(providers, "request") as send:
            with self.assertRaisesRegex(AppError, "reservation"):
                gateway.request(path, payload, headers)
            gateway.pending.add("one")
            with self.assertRaisesRegex(AppError, "selected resident model"):
                gateway.request(path, {**payload, "model": "other"}, headers)
            with self.assertRaisesRegex(AppError, "128 KiB"):
                large = deepcopy(payload)
                large["messages"][1]["content"] = "é" * 70000
                gateway.request(path, large, headers)
            send.assert_not_called()
            send.return_value = {
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 3,
                    "total_tokens": 13,
                },
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            }
            self.assertEqual(
                gateway.request(path, payload, headers)["usage"]["total_tokens"], 13
            )
            with self.assertRaisesRegex(AppError, "reservation"):
                gateway.request(path, payload, headers)
            send.assert_called_once()
        for invalid in (
            None,
            {},
            {"prompt_tokens": True, "completion_tokens": 1},
            {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 55},
            {"prompt_tokens": 1, "completion_tokens": providers.MAX_OUTPUT + 1},
        ):
            with self.assertRaisesRegex(AppError, "reservation stays held"):
                providers.completion("openai", {**send.return_value, "usage": invalid})

    def test_direct_quota_and_redaction(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "private-test-key"}):
            with (
                patch.object(
                    urllib.request.OpenerDirector,
                    "open",
                    return_value=BytesIO(
                        b'{"residency_provider_error":{"code":"usage_limit_reached"}}'
                    ),
                ),
                self.assertRaisesRegex(AppError, "valid response"),
            ):
                providers.request("openai", "/chat/completions", b"{}")
            for code in (429, 401, 503):
                error = urllib.error.HTTPError(
                    "https://example.test",
                    code,
                    "private-test-key",
                    {},
                    BytesIO(b"private"),
                )
                with patch.object(
                    urllib.request.OpenerDirector, "open", side_effect=error
                ) as send:
                    if code == 429:
                        from residency.provider_limits import (
                            ProviderQuotaPause,
                            check_completion,
                        )

                        with self.assertRaises(ProviderQuotaPause):
                            check_completion(
                                providers.request("openai", "/chat/completions", b"{}")
                            )
                    else:
                        with self.assertRaises(AppError) as caught:
                            providers.request("openai", "/chat/completions", b"{}")
                        self.assertNotIn("private", str(caught.exception))
                    send.assert_called_once()

    def test_memory_extractor_rejects_placeholder_before_storage(self):
        with patch.dict(os.environ), TemporaryDirectory() as directory:
            from scripts import memory_service

            data = Path(directory)
            (data / "service.json").write_text('{"key":"test-only"}')
            mem0 = Mock()
            model = mem0.Memory.from_config.return_value.llm
            generate = model.generate_response
            with (
                patch.dict(sys.modules, {"mem0": mem0}),
                patch.object(memory_service, "DATA", data),
                patch.object(memory_service, "ThreadingHTTPServer"),
                patch.object(memory_service.signal, "signal"),
                patch("builtins.print"),
            ):
                memory_service.main()

            messages = [{"role": "user", "content": "Asha: I can repair a violin."}]
            for text in ("attributed memory", " Attributed Memory ", " ", None):
                generate.return_value = json.dumps(
                    {"memory": [{"id": "0", "text": text}]}
                )
                with self.assertRaisesRegex(ValueError, "placeholder"):
                    model.generate_response(messages)
            for notes in ([], [{"id": "0", "text": messages[0]["content"]}]):
                generate.return_value = json.dumps({"memory": notes})
                self.assertEqual(
                    model.generate_response(messages), generate.return_value
                )
            prompt, statement = generate.call_args.args[0]
            self.assertNotIn("attributed memory", prompt["content"])
            self.assertEqual(statement, messages[0])

    def test_download(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            package_skill.package(path / "download.zip")
            self.assertEqual(
                (path / "download.zip").read_bytes(),
                (package_skill.ROOT / "village-networking.zip").read_bytes(),
            )
            with ZipFile(path / "download.zip") as archive:
                self.assertEqual(len(archive.namelist()), 58 + len(package_skill.FILES))
                archive.extractall(path)
            root = path / "village-networking"

            def run(*args):
                return subprocess.check_output(
                    [sys.executable, "-B", *args], cwd=root, text=True
                )

            script = "scripts/village.py"
            self.assertEqual(
                run(script, "prompt").strip(),
                (root / "assets/profile-prompt.txt").read_text().strip(),
            )
            self.assertEqual(
                run(script, "models", "--provider", "hermes").splitlines(),
                providers.models("hermes"),
            )
            self.assertTrue(
                run(
                    script,
                    "prompt",
                    "--provider",
                    "anthropic",
                    "--model",
                    "claude-test",
                ).startswith("The organizer plans to use Anthropic (claude-test)")
            )
            run(
                script,
                "setup",
                "--run",
                "second",
                "--provider",
                "hermes",
                "--model",
                "gpt-5.6-terra",
            )
            with village.launcher(root / "sandbox/.data/events/second") as live:
                self.assertEqual(live.setup()["network_model"], "gpt-5.6-terra")
            run(script, "setup")
            config = json.loads(
                (root / "sandbox/.data/live-residency/setup.json").read_text()
            )
            self.assertEqual(config["network_model"], "gpt-6.1-sol")
            self.assertEqual(config["network_reasoning_effort"], "high")
            (root / "runs/intros").mkdir(parents=True)
            for i, person in enumerate(profiles(3)):
                (root / f"runs/intros/{i}.json").write_text(json.dumps(person))
            run(
                script,
                "prepare",
                "--profiles",
                "runs/intros",
                "--limit-usd",
                "10",
                "--reserve-usd",
                "1",
            )
            self.assertEqual(
                json.loads((root / "runs/cohort.json").read_text()),
                village.prepare(profiles(3), "10", "1"),
            )
            for kind, event in village.EVENTS["templates"].items():
                out = f"runs/{kind}.json"
                run(script, "template", kind, "--out", out)
                if kind == "custom":
                    event = {
                        "name": "Sunday film club 🎥",
                        "setting": "",
                        "brief": "Talk about the opening shot.",
                        "question": "Which scene would you cut?",
                    }
                    (root / out).write_text(json.dumps(event))
                prompt = run(script, "prompt", "--event", out).strip()
                self.assertEqual(prompt, village.profile_prompt(event))
                self.assertIn(event["question"], prompt)
                self.assertIn("Ask me separately", prompt)
                self.assertNotIn("at a networking event", prompt)
                run(script, "setup", "--event", out, "--run", kind)
                host = root / "sandbox/.data/events" / kind
                self.assertEqual(json.loads((host / "event.json").read_text()), event)
                self.assertIn(event["brief"], (host / "USER.md").read_text())
                self.assertEqual((host / "setup.json").stat().st_mode & 0o077, 0)
                self.assertFalse((host / "state").exists())
            self.assertIn("Dhun", (root / "sandbox/USER.md").read_text())
            check = json.loads(run("sandbox/scripts/check_sandbox.py", "--seed", "42"))
            self.assertEqual(check["completed_calls"], 4)


class HostTest(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)

    def make_host(self, people, config=None, factory=None):
        if config is None:
            tests_dir = village.SANDBOX / ".data"
            tests_dir.mkdir(mode=0o700, exist_ok=True)
            directory = self.resources.enter_context(TemporaryDirectory(dir=tests_dir))
            config = Settings(
                data_dir=Path(directory) / "state",
                join_code="local-test-invitation",
                hermes_model="gpt-6.1-sol",
                hermes_reasoning_effort="high",
            )
        self.gateway = ScriptedGateway({})

        def open_server():
            server = (
                factory(("127.0.0.1", 0), config)
                if factory
                else ResidencyServer(("127.0.0.1", 0), config, hermes=self.gateway)
            )
            server.continue_existing_rooms = True
            server.sandbox = LiveCohort(server)
            return server

        with open_server() as initial:
            cohort = initial.sandbox
            token, _ = cohort.signup(
                {
                    "name": "Test Host",
                    "email": "host@example.test",
                    "password": "local-test-password",
                    "join_code": config.join_code,
                }
            )
            initial.store.logout(token)
            rows = village.prepare(people, "10", "1")
            payload = {
                "text": json.dumps(rows),
                "format": "json",
                "use_memory_context": True,
            }
            preview = cohort.preview_import(cohort.owner, payload)
            result = cohort.apply_import(
                cohort.owner,
                {
                    "import": payload,
                    "preview_hash": preview["preview_hash"],
                    "confirmed": True,
                },
            )
            self.assertFalse(result["event_started"])
            self.assertEqual(result["model_calls"], 0)
        self.server = self.resources.enter_context(open_server())
        self.client = Mock(spec=LocalMemoryClient)
        self.client.search.return_value = {"results": []}
        self.client.list_notes.return_value = {"results": []}
        self.server.semantic = AgentMem0(self.server, self.client)
        self.server.cycle = SleepCycle(self.server, self.client)
        self.server.agent_tools = AgentTools(self.server)
        self.host = self.server.sandbox.owner
        self.event = self.server.event
        self.store = self.server.store
        self.event.state.update(
            event_id="test-event", starting_identities=self.event.personas
        )
        return list(self.event.personas)

    def room(self, sender, peers, body):
        result = self.store.conversation_action(
            sender, {"start_conversations": [{"with": peers, "body": body}]}
        )
        room = result["created_conversations"][0]
        self.event.rooms.add(room)
        return room

    def send(self, sender, room, body):
        self.store.conversation_action(
            sender, {"messages": [{"conversation_id": room, "body": body}]}
        )

    def start_scripted_event(self):
        # Use the upstream gateway fixture so each worker opens a room and ends.
        members = list(self.event.personas)
        for i, member in enumerate(members):
            self.gateway.peers[member] = [members[(i + 1) % len(members)]]
        self.server.sandbox.start(self.host, {"npc_enabled": False})
        for thread in self.event.threads:
            thread.join(timeout=60)
            self.assertFalse(thread.is_alive())
        self.assertEqual(
            self.event.state["status"], "completed", self.event.state.get("error")
        )
        self.assertEqual(self.event.state["completed_calls"], len(members))
        self.assertEqual(self.event.state["message_count"], len(members))
        self.assertIsNone(self.event.state["max_calls"])

    def test_each_provider_runs_a_three_resident_event(self):
        # Use the actual named host, ledger and HTTP request builders. Only
        # replace the remote provider and the local GPU service.
        base = village.SANDBOX / ".data"
        base.mkdir(exist_ok=True, mode=0o700)
        root = Path(self.resources.enter_context(TemporaryDirectory(dir=base)))
        self.resources.enter_context(
            patch.object(village, "run_directory", side_effect=lambda run: root / run)
        )
        source = root / "event.json"
        source.write_text(json.dumps(village.EVENTS["templates"]["workshop"]))
        for provider, info in providers.PROVIDERS.items():
            if provider == "hermes":
                continue
            with self.subTest(provider=provider):
                self.run_provider_case(provider, info, source, root)

    def run_provider_case(self, provider, info, source, root):
        model = info["models"][0]
        sent = []
        routes = []

        def respond(req, timeout):
            self.assertTrue(req.full_url.startswith(info["base"] + "/"))
            headers = {k.lower(): v for k, v in req.header_items()}
            if provider == "anthropic":
                self.assertEqual(headers["x-api-key"], "test-credential")
                self.assertIn("anthropic-version", headers)
            elif provider == "ollama":
                self.assertNotIn("authorization", headers)
            else:
                self.assertEqual(headers["authorization"], "Bearer test-credential")
            if req.get_method() == "GET":
                self.assertEqual(req.full_url, info["base"] + "/models")
                self.assertIsNone(req.data)
                routes.append(provider)
                return BytesIO(json.dumps({"data": [{"id": model}]}).encode())
            packet = json.loads(req.data)
            sent.append(packet["model"])
            self.assertEqual(packet["model"], model)
            self.assertFalse(packet["stream"])
            self.assertNotIn("test-credential", str(packet))
            self.assertNotIn("model_options", packet)
            self.assertNotIn("tools", packet)
            self.assertEqual(
                packet[
                    "max_completion_tokens" if provider == "openai" else "max_tokens"
                ],
                providers.MAX_OUTPUT,
            )
            if provider == "openrouter":
                self.assertFalse(packet["provider"]["allow_fallbacks"])
            if provider == "anthropic":
                self.assertTrue(req.full_url.endswith("/messages"))
                self.assertIn("resident", packet["system"])
                self.assertEqual(len(packet["messages"]), 1)
            else:
                self.assertTrue(req.full_url.endswith("/chat/completions"))
                self.assertEqual(len(packet["messages"]), 2)
            context = json.loads(packet["messages"][-1]["content"])
            self.assertIn("A skill swap", context["room_prompt"])
            response = self.gateway.request("/v1/chat/completions", packet)
            if provider == "anthropic":
                response = {
                    "content": [
                        {
                            "type": "text",
                            "text": response["choices"][0]["message"]["content"],
                        }
                    ],
                    "stop_reason": "end_turn",
                    "usage": {
                        "input_tokens": 8,
                        "cache_read_input_tokens": 2,
                        "output_tokens": 5,
                    },
                }
            return BytesIO(json.dumps(response).encode())

        def exercise():
            self.assertFalse(sent)
            self.assertEqual(routes, [provider])
            self.assertEqual(live.config().hermes_model, model)
            self.make_host(profiles(3), live.config(), live.ResidencyServer)
            self.start_scripted_event()
            self.assertEqual(sent, [model] * 3)
            self.assertEqual(self.event.state["model"], model)
            accounts = self.server.sandbox.accounts.view(self.host)
            self.assertAlmostEqual(
                accounts["per_call_reservation_usd"],
                (providers.MAX_INPUT * 0.25 + providers.MAX_OUTPUT * 1.25) / 1e6,
            )
            for account in accounts["agents"]:
                self.assertEqual(account["wallet"]["spent_usd"], 9 / 1e6)
                self.assertEqual(account["wallet"]["held_usd"], 0)
                self.assertEqual(account["usage"][0]["status"], "recorded")
            self.assertFalse(self.server.hermes.pending)
            app = (server.PUBLIC / "app.js").read_text()
            self.assertIn(info["name"] + " (" + model + ")", app)
            self.assertNotIn("Hermes/Terra", app)

        env = {info["key"]: "test-credential"} if info.get("key") else {}
        with patch.dict(os.environ, env, clear=True), village.launcher() as live:
            before = (
                live.config,
                live.ResidencyServer,
                providers.budgets.CALL_HOLD,
                providers.budgets.AgentAccounts,
            )
            village.setup(
                provider,
                source,
                provider=provider,
                model=model,
                input_rate="0.25",
                output_rate="1.25",
            )
            self.assertNotIn(
                "test-credential", (root / provider / "setup.json").read_text()
            )
            with (
                patch.object(
                    urllib.request.OpenerDirector, "open", side_effect=respond
                ),
                patch.object(live, "run", side_effect=exercise),
            ):
                village.host(provider)
            self.assertEqual(
                before,
                (
                    live.config,
                    live.ResidencyServer,
                    providers.budgets.CALL_HOLD,
                    providers.budgets.AgentAccounts,
                ),
            )

    def test_named_events_use_isolated_briefs_and_state(self):
        base = village.SANDBOX / ".data"
        base.mkdir(exist_ok=True, mode=0o700)
        root = Path(self.resources.enter_context(TemporaryDirectory(dir=base)))
        self.resources.enter_context(
            patch.object(village, "run_directory", side_effect=lambda run: root / run)
        )
        source = root / "event.json"
        seen = []
        with village.launcher() as live:
            original = live.DATA
            for kind in ("workshop", "reading-group", "original"):
                event = village.EVENTS["templates"].get(kind)
                source.write_text(json.dumps(event))
                village.setup(kind, source if event else None)
                self.assertEqual(live.DATA, original)
                directory = root / kind
                with self.assertRaises(ValueError):
                    village.setup(kind)
                source.unlink()

                def exercise(directory=directory, event=event):
                    self.assertEqual(live.DATA, directory)
                    config = live.config()
                    self.assertEqual(config.data_dir, directory / "state")
                    members = self.make_host(profiles(3), config)
                    seen.append(
                        (
                            config.join_code,
                            self.store.instance_id,
                            self.server.semantic.scope(members[0]),
                        )
                    )
                    self.gateway.request = Mock(wraps=self.gateway.request)
                    self.start_scripted_event()
                    calls = [
                        call.args[1]["messages"]
                        for call in self.gateway.request.call_args_list
                        if call.args[0] == "/v1/chat/completions"
                    ]
                    self.assertEqual(len(calls), len(members))
                    for system, user in calls:
                        room = json.loads(user["content"])["room_prompt"]
                        if event:
                            self.assertEqual(room, village.room_prompt(event))
                            self.assertNotIn("Dhun", room)
                            self.assertNotIn(event["brief"], system["content"])
                            self.assertNotIn("networking test", system["content"])
                            self.assertIn("three or more residents", system["content"])
                        else:
                            self.assertEqual(
                                room, (village.SANDBOX / "USER.md").read_text()
                            )
                            self.assertIn("networking test", system["content"])

                with patch.object(live, "run", side_effect=exercise):
                    village.host(kind)
                self.assertEqual(live.DATA, original)
                if event:
                    (directory / "USER.md").write_text("wrong brief")
                    with self.assertRaisesRegex(ValueError, "differs"):
                        village.host(kind)
        for column in zip(*seen):
            self.assertEqual(len(set(column)), 3)

    def test_group_visibility_and_rejoin(self):
        a, b, c, d = self.make_host(profiles(4))
        room = self.room(a, [b, c], "before joining")
        self.store.conversation_action(d, {"join_conversations": [room]})
        self.send(b, room, "visible")
        self.store.conversation_action(d, {"leave_conversations": [room]})
        self.send(c, room, "away")
        self.store.conversation_action(d, {"join_conversations": [room]})
        self.send(a, room, "back")
        context = self.event.context(d)
        self.assertEqual(
            [item["body"] for item in context["recent_messages"]], ["visible", "back"]
        )
        self.assertNotIn("before joining", json.dumps(context))
        self.assertNotIn("away", json.dumps(context))
        self.assertEqual(len(self.event.context(c)["recent_messages"]), 4)

    def test_agent_chosen_notes_and_paged_recall(self):
        a, b, c = self.make_host(profiles(3))
        room = self.room(b, [a], "A sensor by the gate")
        tools = self.server.agent_tools
        first = tools.dispatch(a, "conversation_recall", {"peer_id": b})["messages"][0]
        self.assertFalse(tools.dispatch(a, "person_note_read", {"peer_id": b})["found"])
        args = {
            "peer_id": b,
            "text": "Ask about the gate.",
            "expected_revision": 0,
            "source_message_ids": [first["id"]],
        }
        self.assertEqual(tools.dispatch(a, "person_note_write", args)["revision"], 1)
        with self.assertRaises(AppError):
            tools.dispatch(a, "person_note_write", args)
        with self.assertRaises(AppError):
            tools.dispatch(c, "person_note_write", args)
        args.update(expected_revision=1, text="Check the gate after lunch.")
        tools.dispatch(a, "person_note_write", args)
        saved = tools.dispatch(a, "person_note_read", {"peer_id": b})
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["text"], args["text"])
        self.assertFalse(tools.dispatch(c, "person_note_read", {"peer_id": b})["found"])
        for i in range(32):
            self.send(b, room, f"reading {i}")
        view = self.event.context(a)
        self.assertNotIn(first["body"], str(view["recent_messages"]))
        self.assertEqual(view["person_notes_index"][0]["revision"], 2)
        self.assertEqual(view["encounter_index"][0]["witnessed_messages"], 33)
        params = {"conversation_id": room, "limit": 12}
        messages = []
        for _ in range(3):
            page = tools.dispatch(a, "conversation_recall", params)
            messages = page["messages"] + messages
            params["before_seq"] = page["earlier_before_seq"]
        self.assertEqual(len(messages), 33)
        self.assertEqual(messages[0], first)
        self.assertIsNone(params["before_seq"])
        self.server.memory.set_policy(a, {"network_context": False})
        self.assertEqual(self.event.context(a)["person_notes_index"], [])
        with self.assertRaises(AppError):
            tools.dispatch(a, "person_note_read", {"peer_id": b})
        self.server.memory.set_policy(a, {"capture_conversations": False})
        with self.assertRaises(AppError):
            tools.dispatch(a, "person_note_write", {**args, "expected_revision": 2})

    def test_memory_and_reflection(self):
        people = profiles(3)
        people[0]["memory"]["exclude_terms"] = ["exclude this"]
        people[2]["memory"].update(
            network_context=False, capture_conversations=False, recall_enabled=False
        )
        a, b, c = self.make_host(people)
        room = self.room(b, [a], "original sensor suggestion")
        self.send(b, room, "exclude this")
        self.room(b, [c], "unseen")
        semantic = self.server.semantic
        sources = semantic.sources(a)
        self.assertEqual([s["body"] for s in sources], ["original sensor suggestion"])
        note = {
            "id": "saved",
            "memory": "sensor suggestion",
            "metadata": {"source_keys": [sources[0]["key"]]},
        }
        unseen = {
            "id": "hidden",
            "memory": "unseen",
            "metadata": {"source_keys": ["conversation:unknown:0"]},
        }
        self.client.list_notes.return_value = {"results": [note, unseen]}
        self.client.search.return_value = {"results": [note, unseen]}
        semantic.enqueue([a, c])
        semantic.queue.join()
        self.client.add.assert_called_once()
        self.assertEqual(self.client.add.call_args.args[0], semantic.scope(a))
        self.assertTrue(semantic.markdown_path(a).exists())
        for n in range(25):
            self.send(b, room, f"later {n}")
        context = self.event.context(a)
        self.assertEqual(len(context["recent_messages"]), 20)
        self.assertEqual(
            context["private_memory"][0]["sources"][0]["body"],
            "original sensor suggestion",
        )
        self.assertEqual(
            context["memory_retrieval"]["retrieval"],
            "local_markdown_with_mem0_semantic_ranking",
        )
        self.assertNotIn("unseen", json.dumps(context))
        self.assertNotIn("private_memory", self.event.context(c))
        query = self.client.search.call_args.args[1]
        self.assertIn("Soil temperature", query)
        self.assertIn("later 24", query)
        self.client.search.side_effect = AppError("offline")
        self.assertEqual(
            self.event.context(a)["memory_retrieval"]["retrieval"],
            "local_markdown_lexical_fallback",
        )
        reflection = {"summary": "Remember the sensor", **{k: [] for k in CATEGORIES}}
        self.client.reflect.return_value = reflection
        cycle = self.server.cycle
        cycle.state.update(enabled=True, event_id="test-event", day=1, day_start_seq=0)
        cycle._reflect_day()
        self.assertEqual(cycle.state["phase"], "sleeping", cycle.state)
        self.assertEqual(self.client.reflect.call_count, 2)
        self.assertEqual(
            self.event.context(a)["previous_reflection"]["summary"],
            reflection["summary"],
        )
        self.assertTrue(
            semantic.markdown_path(a).with_name("REFLECTION-day-1.md").exists()
        )
        with self.assertRaises(AppError):
            validate_reflection(
                {
                    **reflection,
                    "takeaways": [{"text": "wrong", "source_ids": ["unknown"]}],
                },
                [],
            )
        previous_scope = semantic.scope(a)
        cycle.abort(self.host)
        self.start_scripted_event()
        self.assertNotEqual(previous_scope, semantic.scope(a))
        self.assertIsNone(self.event.context(a)["previous_reflection"])
        self.assertEqual(self.event.context(a)["private_memory"], [])

    def test_full_capacity_and_long_context(self):
        people = profiles(50)
        for person in people:
            person["identity"].update(
                cv="Large profile. " * 950, skills="Skills. " * 220
            )
        members = self.make_host(people)
        self.assertEqual(len(members), 50)
        self.assertEqual(self.event.gate.capacity, 3)
        a, b = members[:2]
        older = self.room(b, [a], "question still waiting")
        for peer in members[2:16]:
            self.room(a, [peer], "sent by me")
        active = self.room(a, [members[-1]], "start")
        for i in range(40):
            self.send(a, active, "notes " * 450)
        context = self.event.context(a)
        self.assertEqual(context["coverage"]["directory_residents"], 50)
        self.assertTrue(context["coverage"]["identity_text_clipped"])
        self.assertLessEqual(
            len(json.dumps(context, ensure_ascii=False).encode()), 110000
        )
        self.assertEqual(len(context["conversation_threads"]), 12)
        self.assertEqual(context["conversation_threads"][0]["conversation_id"], older)
        self.assertGreater(
            context["total_witnessed_event_messages"], len(context["recent_messages"])
        )
        self.assertEqual(
            len(self.store.conversation_state(a)["conversation_messages"]), 56
        )
        self.assertEqual(
            len(self.event.personas[a]["cv"]), len(people[0]["identity"]["cv"].strip())
        )
        self.start_scripted_event()


if __name__ == "__main__":
    unittest.main()

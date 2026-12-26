"""Organizer-selected models for resident turns in one named host process."""

import json
import os
import re
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from residency import budgets
from residency.config import Settings
from residency.gateway_guard import MAX_INPUT_BYTES
from residency.hermes import NoRedirect
from residency.store import AppError

PROVIDERS = json.loads(
    (Path(__file__).resolve().parents[1] / "assets/providers.json").read_text(
        encoding="utf-8"
    )
)
MAX_INPUT = MAX_INPUT_BYTES + 8192
MAX_OUTPUT = 8192
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,149}")
BILLING = "Estimated from the selected model’s token rates. Check actual charges with your provider."


def selection(provider, model):
    if provider not in PROVIDERS:
        raise ValueError("Unknown provider.")
    if provider == "hermes" and model is None:
        model = PROVIDERS["hermes"]["models"][0]
    if (
        not isinstance(model, str)
        or not ID.fullmatch(model)
        or model.startswith(("sk-", "AIza"))
    ):
        raise ValueError("Choose a model ID from this provider with --model.")
    if provider == "hermes" and model not in PROVIDERS["hermes"]["models"]:
        raise ValueError("Choose one of the guarded Hermes models.")
    if provider == "openrouter" and (
        "/" not in model or model.startswith("openrouter/")
    ):
        raise ValueError("Choose a specific OpenRouter model as publisher/model.")
    return model


def rates(provider, input_rate, output_rate):
    if provider == "hermes":
        if input_rate is not None or output_rate is not None:
            raise ValueError("The original Hermes routes use their bundled rates.")
        return None
    if provider == "ollama" and input_rate is None and output_rate is None:
        # Retain a finite simulated allowance even without a provider bill.
        return ["2", "10"]
    values = [input_rate, output_rate]
    for value in values:
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,6})?", value)
            or not 0 < Decimal(value) <= 10000
        ):
            raise ValueError(
                "Set --input-rate and --output-rate in USD per million tokens. Use positive values up to 10000 with at most six decimals."
            )
    return values


def request(provider, path, body=None):
    info = PROVIDERS[provider]
    headers = {"Content-Type": "application/json"}
    if "key" in info:
        key = os.environ.get(info["key"], "").strip()
        if not key or not key.isascii() or not key.isprintable():
            raise ValueError(f"Set {info['key']} in the host environment.")
        if provider == "anthropic":
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        else:
            headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(info["base"] + path, data=body, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(req, timeout=180 if body else 20) as response:
            raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise ValueError()
            result = json.loads(raw)
            # Only an actual HTTP 429 can release a reservation as rejected.
            if not isinstance(result, dict) or (
                "error" in result or "residency_provider_error" in result
            ):
                raise ValueError()
            return result
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 429 and body is not None:
            return {"residency_provider_error": {"code": "usage_limit_reached"}}
        raise AppError(
            f"{info['name']} returned HTTP {exc.code}. No retry was made.", 502
        ) from None
    except (ValueError, OSError):
        raise AppError(
            f"Could not read a valid response from {info['name']}. No retry was made.",
            502,
        ) from None


def models(provider):
    if provider == "hermes":
        return PROVIDERS[provider]["models"]
    result = set()
    path = "/models"
    cursors = set()
    while True:
        page = request(provider, path)
        for row in page.get("data") or []:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                model = row["id"]
                if provider == "gemini":
                    model = model.removeprefix("models/")
                if ID.fullmatch(model):
                    result.add(model)
        if provider != "anthropic" or not page.get("has_more"):
            break
        cursor = page.get("last_id")
        if not isinstance(cursor, str) or cursor in cursors or len(cursors) >= 100:
            raise AppError("Invalid provider model list.", 502)
        cursors.add(cursor)
        path = "/models?" + urlencode({"after_id": cursor})
    if not result:
        raise AppError(
            "No model IDs returned. Check the account or local installation.", 503
        )
    return sorted(result)


def wire_request(provider, model, messages):
    if len(messages) != 2 or [m["role"] for m in messages] != ["system", "user"]:
        raise AppError("Only resident turns are allowed on this connection.")
    body = {"model": model, "messages": messages, "stream": False}
    path = "/chat/completions"
    if provider == "anthropic":
        path = "/messages"
        body.update(system=messages[0]["content"], messages=messages[1:])
    if provider == "openrouter":
        body["provider"] = {"allow_fallbacks": False}
    body["max_completion_tokens" if provider == "openai" else "max_tokens"] = MAX_OUTPUT
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > MAX_INPUT_BYTES:
        raise AppError("The provider input exceeds 128 KiB. No request was sent.", 413)
    return path, raw


def completion(provider, result):
    """Return just the text and token usage needed by the original host."""
    if result.get("residency_provider_error"):
        return result
    try:
        usage = result["usage"]
        if provider == "anthropic":
            counts = [
                usage["input_tokens"],
                usage.get("cache_creation_input_tokens", 0),
                usage.get("cache_read_input_tokens", 0),
            ]
            if any(type(n) is not int or n < 0 for n in counts):
                raise ValueError()
            p, o = sum(counts), usage["output_tokens"]
            text = "".join(b["text"] for b in result["content"] if b["type"] == "text")
            stop = result["stop_reason"] == "end_turn"
        else:
            p, o = usage["prompt_tokens"], usage["completion_tokens"]
            choice = result["choices"][0]
            text = choice["message"]["content"]
            stop = choice["finish_reason"] == "stop"
        if (
            type(p) is not int
            or type(o) is not int
            or not 0 < p <= MAX_INPUT
            or not 0 <= o <= MAX_OUTPUT
            or usage.get("total_tokens", p + o) != p + o
        ):
            raise ValueError()
    except (TypeError, KeyError, ValueError, IndexError):
        raise AppError(
            "Missing or invalid provider result. The reservation stays held.", 502
        ) from None
    return {
        "choices": [
            {
                "message": {"content": text},
                "finish_reason": "stop" if stop else "incomplete",
            }
        ],
        "usage": {"prompt_tokens": p, "completion_tokens": o, "total_tokens": p + o},
    }


class ResidentGateway:
    """In-process guard for single, stateless, pre-reserved provider calls."""

    def __init__(self, provider, model, prices):
        self.provider = provider
        self.model = selection(provider, model)
        self.input_rate, self.output_rate = map(Decimal, rates(provider, *prices))
        self.hold = self.cost(MAX_INPUT, MAX_OUTPUT)
        self.pending = set()
        self.lock = threading.Lock()
        self.verified = False

    def cost(self, p, o):
        return int(
            (p * self.input_rate + o * self.output_rate).to_integral_value(
                rounding=ROUND_CEILING
            )
        )

    def check(self):
        if not self.verified:
            if self.model not in models(self.provider):
                raise AppError(
                    f"{self.model} was not listed by {self.provider}. Check the account and model ID.",
                    503,
                )
            self.verified = True
        return {"status": "ready", "message": f"{self.provider} · {self.model}"}

    def health(self):
        return self.check()

    def request(self, path, payload=None, headers=None, *, timeout=None):
        if path == "/health":
            self.check()
            return {"residency_budget_guard": budgets.GUARD}
        if (
            path != "/v1/chat/completions"
            or not payload
            or payload.get("model") != self.model
        ):
            raise AppError(
                "This connection only serves the selected resident model.", 403
            )
        endpoint, raw = wire_request(self.provider, self.model, payload["messages"])
        key = (headers or {}).get("Idempotency-Key")
        with self.lock:
            if key not in self.pending:
                raise AppError(
                    "A fresh allowance reservation is required for this call.", 403
                )
            self.pending.remove(key)
        return completion(self.provider, request(self.provider, endpoint, raw))

    def chat(self, *_):
        raise AppError("This provider is configured only for budgeted resident turns.")


class DirectAccounts(budgets.AgentAccounts):
    def reserve(self, owner, event_id, call, request_ids):
        entry = super().reserve(owner, event_id, call, request_ids)
        if entry is None:
            raise AppError("Set a spending allowance for each resident first.")
        if entry:
            gateway = self.server.hermes
            key = f"residency:{self.server.store.instance_id}:event:{event_id}:member:{owner}:call:{call}"
            with gateway.lock:
                gateway.pending.add(key)
            entry["dispatch_key"] = key
        return entry

    def unknown(self, entry):
        if entry:
            gateway = self.server.hermes
            with gateway.lock:
                gateway.pending.discard(entry["dispatch_key"])
        super().unknown(entry)

    def settle(self, entry, response):
        # Only normalized completions reach settlement. Round once to integer microdollars.
        usage = response["usage"]
        p, o = usage["prompt_tokens"], usage["completion_tokens"]
        cost = self.server.hermes.cost(p, o)
        with self.lock, self.server.store.db() as db:
            db.execute(
                """UPDATE agent_usage SET status='recorded',cost_usd=?,input_tokens=?,
                       output_tokens=?,total_tokens=? WHERE id=? AND status='pending'""",
                (cost, p, o, p + o, entry["id"]),
            )

    def view(self, actor):
        data = super().view(actor)
        gateway = self.server.hermes
        data.update(
            billing_note=BILLING,
            rates={
                "input_per_million": float(gateway.input_rate),
                "output_per_million": float(gateway.output_rate),
            },
        )
        return data


@contextmanager
def direct_host(live, config):
    """Install a single route in this foreground process. Preserve the pinned sandbox."""
    from residency import server  # Only the Linux host requires fcntl.

    provider = config["network_provider"]
    gateway = ResidentGateway(
        provider, config["network_model"], config["network_rates"]
    )
    gateway.check()
    settings = Settings(
        data_dir=live.DATA / "state",
        join_code=config["join_code"],
        public_origin="http://127.0.0.1:7380",
        hermes_model=gateway.model,
    )
    original = (
        live.config,
        live.ResidencyServer,
        budgets.AgentAccounts,
        budgets.CALL_HOLD,
        server.PUBLIC,
    )
    label = PROVIDERS[provider]["name"]
    # The original controls name a particular provider and subscription. Render
    # a private copy with this run's disclosure, leaving the originals intact.
    with TemporaryDirectory(dir=live.DATA) as directory:
        public = Path(directory)
        for name in ("index.html", "styles.css", "app.js"):
            content = (server.PUBLIC / name).read_text(encoding="utf-8")
            if name == "app.js":
                content = content.replace(
                    "Hermes/Terra", label + " (" + gateway.model + ")"
                )
                content = content.replace("Hermes →", label + " →").replace(
                    "Hermes connected", label + " connected"
                )
                content = content.replace(
                    "Linked ChatGPT usage is subscription-included.", BILLING
                )
                content = content.replace(
                    "$1.90 hold", f"${gateway.hold / 1e6:.6f} hold"
                )
                content = content.replace("['assistant','✳','Think with Hermes'],", "")
            (public / name).write_text(content, encoding="utf-8")
        try:
            live.config = lambda: settings
            live.ResidencyServer = lambda address, cfg: server.ResidencyServer(
                address, cfg, hermes=gateway
            )
            budgets.AgentAccounts = DirectAccounts
            budgets.CALL_HOLD = gateway.hold
            server.PUBLIC = public
            yield
        finally:
            (
                live.config,
                live.ResidencyServer,
                budgets.AgentAccounts,
                budgets.CALL_HOLD,
                server.PUBLIC,
            ) = original

#!/usr/bin/env python3
"""Prepare profiles and host events with the original Zugrama sandbox."""

import argparse
import json
import os
import re
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / "sandbox"
sys.path.insert(0, str(SANDBOX))

import providers
from residency import identity_document, onboarding
from residency.budgets import dollars
from residency.cohort_capacity import MAX_RESIDENTS
from residency.identity import FIELDS, PRIVATE
from residency.store import AppError


def read_profiles(path):
    if not path.is_dir():
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise ValueError(
                "Provide a JSON list or a folder of individual .json files."
            )
        return data
    profiles = []
    for file in sorted(path.glob("*.json")):
        if file.is_symlink() or not file.is_file():
            raise ValueError(f"Expected a regular profile file at {file}.")
        try:
            profiles.append(json.loads(file.read_text(encoding="utf-8")))
        except ValueError as error:
            raise ValueError(f"{file.name} — {error}") from error
    return profiles


def bundle(profile, budget):
    """Use the original identity and memory validators, then its own import format."""
    if not isinstance(profile, dict):
        raise TypeError("Expected one approved profile object per person.")
    if set(profile) == {"name", "intro"}:
        # Early two-field profiles gave no permission for memory capture or use.
        profile = {
            "identity": {"name": profile["name"], "introduction": profile["intro"]},
            "memory": {
                "capture_conversations": False,
                "recall_enabled": False,
                "network_context": False,
                "instructions": "",
                "exclude_terms": [],
            },
        }
    if set(profile) != {"identity", "memory"}:
        raise ValueError("Expected only identity and memory in a reviewed profile.")
    identity = profile["identity"]
    if not isinstance(identity, dict) or set(identity) - (set(FIELDS) - PRIVATE):
        raise ValueError("Use only public identity fields in a prompt-based profile.")
    if (
        not isinstance(profile["memory"], dict)
        or "network_context" not in profile["memory"]
    ):
        raise ValueError("Choose whether the agent may use its notes during the event.")
    draft = identity_document.review({"identity": identity})
    item = {
        "schema": "dhun-residency-onboarding/v1",
        "markdown": draft["markdown"],
        "memory": onboarding.memory_preferences(profile["memory"]),
        "budget": budget,
    }
    onboarding.prepare({"bundle": item})
    return item


def prepare(profiles, limit, reserve):
    if not 2 <= len(profiles) <= MAX_RESIDENTS:
        raise ValueError(f"Supply 2 to {MAX_RESIDENTS} approved profiles.")
    if dollars(reserve) > dollars(limit):
        raise ValueError("The wrap-up reserve must fit inside the allowance.")
    budget = {"limit_usd": limit, "reserve_usd": reserve}
    rows = []
    names = set()
    for index, profile in enumerate(profiles, 1):
        try:
            row = bundle(profile, budget)
        except (TypeError, ValueError, AppError) as error:
            raise ValueError(f"Profile {index} — {error}") from error
        name = identity_document.parse(row["markdown"])["name"].strip().casefold()
        if name in names:
            raise ValueError(f"Profile {index} needs a distinct display name.")
        names.add(name)
        rows.append(row)
    if (
        len(json.dumps(rows, ensure_ascii=False, indent=2).encode()) + 1
        > 5 * 1024 * 1024
    ):
        raise ValueError(
            "The host accepts imports up to 5 MB. Split this group into batches."
        )
    return rows


EVENTS = json.loads((ROOT / "assets/events.json").read_text(encoding="utf-8"))
LIMITS = {"name": 100, "setting": 800, "brief": 3000, "question": 500}


def read_event(path):
    if path.stat().st_size > 64 * 1024:
        raise ValueError("Event file exceeds 64 KB.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.keys() != LIMITS.keys():
        raise ValueError("Use only name, setting, brief and question in event.json.")
    result = {}
    for key, size in LIMITS.items():
        value = data[key]
        if not isinstance(value, str) or len(value) > size:
            raise ValueError(f"Use up to {size} characters of text for {key}.")
        value = value.strip()
        if not value and key != "setting":
            raise ValueError(f"Fill in the event {key}.")
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]", value) or (
            key == "name" and ("\n" in value or "\t" in value)
        ):
            raise ValueError(f"Unexpected control character in event {key}.")
        result[key] = value
    return result


def profile_prompt(event=None):
    prompt = (ROOT / "assets/profile-prompt.txt").read_text(encoding="utf-8").strip()
    if event is None:
        return prompt
    # The host's text stays out of the participant's trusted instructions.
    return "\n\n".join(
        (
            EVENTS["profileIntro"],
            json.dumps(event, ensure_ascii=False, indent=2),
            prompt.split("\n\n", 1)[1],
        )
    )


def room_prompt(event):
    parts = [
        "# " + event["name"],
        event["setting"],
        event["brief"],
        "## A question for participants\n\n" + event["question"],
        "These are invitations. You choose whom to meet, what to discuss and whether to collaborate.",
    ]
    return "\n\n".join(part for part in parts if part) + "\n"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def run_directory(run):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", run):
        raise ValueError(
            "Choose a run name of 1–48 lowercase letters, digits, - or _. Start with a letter or digit."
        )
    path = SANDBOX / ".data/events" / run
    if path.resolve() != path:
        raise ValueError("Choose a run directory without symlinks.")
    return path


@contextmanager
def launcher(directory=None, tailored=False):
    """The original launcher serves one cohort per process on port 7380."""
    if str(SANDBOX / "scripts") not in sys.path:
        sys.path.insert(0, str(SANDBOX / "scripts"))
    import live_residency as live
    from residency import event, hermes

    original = live.DATA, event.APP_ROOT, hermes.APP_ROOT, event.SYSTEM
    try:
        if directory is not None:
            live.DATA = directory
        if tailored:
            # Only these two modules read USER.md. Leave service, storage and
            # tool roots in the original sandbox. Host input stays in user context.
            event.APP_ROOT = hermes.APP_ROOT = directory
            event.SYSTEM = event.SYSTEM.replace(
                "an open-ended residency networking test",
                "the event described in room_prompt",
            )
        yield live
    finally:
        live.DATA, event.APP_ROOT, hermes.APP_ROOT, event.SYSTEM = original


def setup(
    run=None,
    event_path=None,
    *,
    provider="hermes",
    model=None,
    input_rate=None,
    output_rate=None,
):
    model = providers.selection(provider, model)
    prices = providers.rates(provider, input_rate, output_rate)
    if provider != "hermes" and not run:
        raise ValueError("Choose a fresh --run name for this provider.")

    if event_path and not run:
        raise ValueError("Choose a fresh --run name for this event.")
    event = read_event(event_path) if event_path else None
    directory = run_directory(run) if run is not None else None
    with launcher(directory) as live:
        if directory is not None:
            try:
                directory.mkdir(parents=True, mode=0o700)
            except FileExistsError:
                raise ValueError(
                    f"Run {run} already exists. Choose another name or reopen it with host --run {run}."
                ) from None
            if event:
                write_json(directory / "event.json", event)
                (directory / "USER.md").write_text(room_prompt(event), encoding="utf-8")
        target = live.DATA / "setup.json"
        if target.exists():
            raise ValueError(f"Existing setup preserved at {target}.")
        config = live.setup()
        config.update(network_provider=provider, network_model=model)
        if provider == "hermes":
            config["network_reasoning_effort"] = "high"
        else:
            config["network_rates"] = prices
        if run:
            config["event_context"] = "custom" if event else "zugrama"
        live.private_json(target, config)
    print(f"Resident model — {providers.PROVIDERS[provider]['name']} / {model}")
    print(f"Host settings and private join code written to {target}. No event started.")
    if run:
        print(f"Launch this host with python3 -B scripts/village.py host --run {run}")


def host(run):
    directory = run_directory(run)
    config = json.loads((directory / "setup.json").read_text(encoding="utf-8"))
    tailored = config.get("event_context") == "custom"
    if tailored:
        event = read_event(directory / "event.json")
        if (directory / "USER.md").read_text(encoding="utf-8") != room_prompt(event):
            raise ValueError(
                "The saved room prompt differs from the event. Restore the original files."
            )
        print(f"Hosting {event['name']} ({run})", flush=True)
    elif config.get("event_context") != "zugrama":
        raise ValueError("Missing event settings. Check the run name.")
    provider = config.get("network_provider", "hermes")
    model = providers.selection(provider, config.get("network_model"))
    print(
        f"Resident model — {providers.PROVIDERS[provider]['name']} / {model}",
        flush=True,
    )
    with launcher(directory, tailored) as live:
        if provider == "hermes":
            live.run()
        else:
            prices = config.get("network_rates")
            if not isinstance(prices, list) or len(prices) != 2:
                raise ValueError("Missing provider rates for this run.")
            with providers.direct_host(live, config):
                live.run()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    template = commands.add_parser("template", help="Write an editable event file")
    template.add_argument("kind", choices=EVENTS["templates"])
    template.add_argument("--out", type=Path, default=Path("event.json"))
    prompt = commands.add_parser(
        "prompt", help="Print the profile prompt for any agent"
    )
    prompt.add_argument("--event", type=Path, help="Path to your event.json")
    prompt.add_argument("--provider", choices=providers.PROVIDERS, default="hermes")
    prompt.add_argument(
        "--model", help="Tell participants which model the organizer chose"
    )
    listing = commands.add_parser(
        "models", help="List provider model IDs without sending profiles"
    )
    listing.add_argument("--provider", choices=providers.PROVIDERS, required=True)
    new = commands.add_parser(
        "setup", help="Choose one provider and model for this event"
    )
    new.add_argument("--provider", choices=providers.PROVIDERS, default="hermes")
    new.add_argument("--model", help="Exact model ID from the provider")
    new.add_argument("--input-rate", help="Input USD per million tokens")
    new.add_argument("--output-rate", help="Output USD per million tokens")
    new.add_argument("--event", type=Path, help="Path to your event.json")
    new.add_argument("--run", help="New private run name, required with --event")
    serve = commands.add_parser("host", help="Open a named host in the foreground")
    serve.add_argument("--run", required=True, help="Name chosen during setup")
    collect = commands.add_parser(
        "prepare", help="Make a local file for the host to review"
    )
    collect.add_argument(
        "--profiles",
        type=Path,
        required=True,
        help="JSON list or folder of approved profiles",
    )
    collect.add_argument(
        "--limit-usd", required=True, help="Host-selected allowance per resident"
    )
    collect.add_argument(
        "--reserve-usd", required=True, help="Wrap-up reserve within each allowance"
    )
    collect.add_argument("--out", type=Path, default=Path("runs/cohort.json"))
    args = parser.parse_args()
    if args.command == "template":
        write_json(args.out, EVENTS["templates"][args.kind])
        print(f"Edit {args.out} before sharing the profile prompt.")
    elif args.command == "prompt":
        model = providers.selection(args.provider, args.model)
        message = profile_prompt(read_event(args.event) if args.event else None)
        if args.provider != "hermes" or model != providers.selection("hermes", None):
            name = providers.PROVIDERS[args.provider]["name"]
            message = (
                f"The organizer plans to use {name} ({model}) for the resident agents.\n\n"
                + message
            )
        print(message)
    elif args.command == "setup":
        providers.selection(args.provider, args.model)
        if args.provider not in ("hermes", "ollama") and sys.stdin.isatty():
            if args.input_rate is None:
                args.input_rate = input(
                    "Input USD per million tokens for this model? "
                ).strip()
            if args.output_rate is None:
                args.output_rate = input(
                    "Output USD per million tokens for this model? "
                ).strip()
        setup(
            args.run,
            args.event,
            provider=args.provider,
            model=args.model,
            input_rate=args.input_rate,
            output_rate=args.output_rate,
        )
    elif args.command == "models":
        print("\n".join(providers.models(args.provider)))
    elif args.command == "host":
        host(args.run)
    else:
        rows = prepare(read_profiles(args.profiles), args.limit_usd, args.reserve_usd)
        write_json(args.out, rows)
        print(
            f"Prepared {len(rows)} profiles in {args.out}. Review the import in Agent setup. No event started."
        )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, OSError, EOFError, AppError) as error:
        sys.exit(f"Stopped. {error}")

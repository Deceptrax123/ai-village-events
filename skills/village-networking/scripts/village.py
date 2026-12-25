#!/usr/bin/env python3
"""Prepare reviewed profiles for the original Zugrama networking host."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / "sandbox"
sys.path.insert(0, str(SANDBOX))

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


def setup():
    # Only initialize a new run. Let the upstream launcher own its setup format.
    sys.path.insert(0, str(SANDBOX / "scripts"))
    import live_residency as live

    target = live.DATA / "setup.json"
    if target.exists():
        raise ValueError(f"Existing setup preserved at {target}.")
    config = live.setup()
    config.update(network_model="gpt-6.1-sol", network_reasoning_effort="high")
    live.private_json(target, config)
    print(f"Host settings and private join code written to {target}. No event started.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prompt", help="Print the profile prompt for any agent")
    commands.add_parser(
        "setup", help="Create a fresh GPT-6.1 Sol / high host configuration"
    )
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
    if args.command == "prompt":
        print((ROOT / "assets/profile-prompt.txt").read_text(encoding="utf-8").strip())
    elif args.command == "setup":
        setup()
    else:
        rows = prepare(read_profiles(args.profiles), args.limit_usd, args.reserve_usd)
        args.out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with args.out.open("x", encoding="utf-8") as file:
            json.dump(rows, file, ensure_ascii=False, indent=2)
            file.write("\n")
        print(
            f"Prepared {len(rows)} profiles in {args.out}. Review the import in Agent setup. No event started."
        )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, OSError, AppError) as error:
        sys.exit(f"Stopped. {error}")

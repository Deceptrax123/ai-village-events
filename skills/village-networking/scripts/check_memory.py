"""Live local Qwen + Mem0 regression test.

Saves synthetic notes under fresh random scopes, as the bundled benchmark does.
Requires the local memory service. Never contacts a resident model or gateway.
"""

import secrets
import sys
from pathlib import Path

EXAMPLES = (
    (
        "I built a solar thermometer for the vegetable beds. I can show you where to place the probe to avoid direct sunlight.",
        "Who could help me measure heat around my crops?",
        "thermometer",
    ),
    (
        "I can repair a snapped violin string and tune the instrument before a recital.",
        "Can anyone fix my broken musical instrument before a concert?",
        "violin",
    ),
    (
        "I run a bakery and teach people to make sourdough loaves with a wild yeast starter.",
        "Who could teach me how to bake bread?",
        "sourdough",
    ),
)


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sandbox"))
    from residency.local_mem0 import LocalMemoryClient
    from residency.memory import default_policy

    client = LocalMemoryClient()
    scope = secrets.token_hex(32)
    policy = default_policy()
    policy.update(
        instructions="Remember sensor suggestions, disagreements and open questions.",
        network_context=True,
    )
    failures = []
    keys = []
    for index, (body, _, keyword) in enumerate(EXAMPLES):
        key = f"conversation:{index:032x}:0"
        keys.append(key)
        source = {
            "key": key,
            "speaker_id": f"{index + 10:032x}",
            "body": body,
            "occurred_at": 1735732800 + index,
            "kind": "joined_conversation",
            "timestamp": f"2025-01-01T12:00:0{index}+00:00",
        }
        results = client.add(scope, [source], policy)["results"]
        print("Saved", [r.get("memory", "") for r in results], flush=True)
        if not any(keyword in r["memory"].lower() for r in results):
            failures.append(f"missing fact about {keyword}")
        if results and not any(source["speaker_id"] in r["memory"] for r in results):
            failures.append(f"missing speaker for {keyword}")
        if index == 0 and any("demonstrated" in r["memory"] for r in results):
            failures.append("offer to demonstrate turned into completed work")
        if any(r["memory"].strip().lower() == "attributed memory" for r in results):
            failures.append("copied prompt placeholder")
    for key, (_, query, keyword) in zip(keys, EXAMPLES):
        results = client.search(scope, query)["results"]
        best = results[0] if results else {}
        print("Top result", keyword, best.get("memory", "none"), flush=True)
        if keyword not in best.get("memory", "").lower():
            failures.append(f"wrong first match for {keyword}")
        if best.get("metadata", {}).get("source_keys") != [key]:
            failures.append(f"wrong attribution for {keyword}")
        if client.search(secrets.token_hex(32), query)["results"]:
            failures.append("note leaked across scopes")
    if failures:
        raise SystemExit("Failed. " + ", ".join(failures))
    print(
        "Passed all three extractions, paraphrased searches, source and isolation checks."
    )


if __name__ == "__main__":
    main()

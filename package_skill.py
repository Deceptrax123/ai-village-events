"""Build the skill without including host state, local runtimes or credentials."""

import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "village-networking"
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "assets/events.json",
    "assets/providers.json",
    "assets/profile-prompt.txt",
    "assets/residents.json",
    "references/hosting.md",
    "scripts/check_memory.py",
    "scripts/village.py",
    "scripts/providers.py",
)


def release_files():
    for name in FILES:
        yield name, (SKILL / name).read_bytes()
    for line in (ROOT / "sandbox.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        content = (SKILL / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(f"Bundled sandbox file has changed: {name}")
        yield name, content


def package(target):
    files = list(release_files())
    with ZipFile(target, "w") as archive:
        for name, content in files:
            info = ZipInfo(f"{SKILL.name}/{name}")
            executable = (SKILL / name).stat().st_mode & 0o111
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            archive.writestr(info, content, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    package(ROOT / "village-networking.zip")

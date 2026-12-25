"""Build the downloadable skill from an explicit list of public files."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "village-networking"
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "assets/profile-prompt.txt",
    "assets/residents.json",
    "assets/example.json",
    "scripts/village.py",
)


def package(target):
    with ZipFile(target, "w") as archive:
        for name in FILES:
            info = ZipInfo(f"{SKILL.name}/{name}")
            info.external_attr = (0o100755 if name.endswith(".py") else 0o100644) << 16
            archive.writestr(
                info, (SKILL / name).read_bytes(), compress_type=ZIP_DEFLATED
            )


if __name__ == "__main__":
    package(ROOT / "village-networking.zip")

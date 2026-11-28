"""Seed the Firestore demo fixtures through the engine."""

import argparse
import os
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project",
        help="Firestore project ID. An explicit project without an emulator targets Cloud Firestore.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Replace demo business data in the local emulator.",
    )
    args = parser.parse_args()

    if args.project is None:
        os.environ.setdefault("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8081")
    project = args.project or os.environ.get("GCP_PROJECT_ID") or "demo-no-project"

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))
    from app.engine.seed import commit_seed

    try:
        counts = commit_seed(project, reset=args.reset)
    except ValueError as exc:
        parser.error(str(exc))
    summary = ", ".join(f"{count} {name}" for name, count in counts.items())
    print(f"Seeded {project} ({summary})")


if __name__ == "__main__":
    main()

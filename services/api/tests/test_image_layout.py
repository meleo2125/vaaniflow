"""The Docker image holds every file the API reads at runtime."""

import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKDIR = Path("srv/services/api")


def copied_into_image(image: Path) -> None:
    """Replay the Dockerfile's COPY lines (not --from) into `image`, the image's filesystem root."""
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        parts = shlex.split(line)
        if not parts or parts[0] != "COPY" or any(p.startswith("--") for p in parts):
            continue
        *sources, target = parts[1:]
        base = image / target[1:] if target.startswith("/") else image / WORKDIR / target
        for source in sources:
            origin = ROOT / source
            dest = base / origin.name if target.endswith("/") else base
            dest.parent.mkdir(parents=True, exist_ok=True)
            if origin.is_dir():
                shutil.copytree(origin, dest, dirs_exist_ok=True)
            else:
                shutil.copy(origin, dest)


def test_pack_and_prompt_load_from_the_image_layout(tmp_path: Path) -> None:
    image = tmp_path
    copied_into_image(image)
    script = (
        "from datetime import datetime\n"
        "from app.packs import load_pack\n"
        "from app.agent.prompt import build_prompt, catalog_block\n"
        "pack = load_pack('distributor_orders')\n"
        "catalog = catalog_block([{'customer_id': 'C-001', 'name': 'A', 'aliases': []}], "
        "[{'sku_id': 'S', 'name': 'B', 'unit': 'bag', 'aliases': []}])\n"
        "assert build_prompt(pack, datetime(2026, 12, 1), 'A', catalog=catalog)\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=image / WORKDIR,
        env={"PYTHONPATH": str(image / WORKDIR), "PATH": ""},
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "ok", result.stderr[-600:]


def test_upload_and_build_context_keep_the_prompt_but_not_other_docs() -> None:
    for name in (".dockerignore", ".gcloudignore"):
        lines = (ROOT / name).read_text().splitlines()
        assert "docs/*" in lines and "!docs/AGENT_PROMPT.md" in lines, name
        assert "contracts" not in lines and ".env" in lines, name

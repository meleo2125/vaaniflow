"""Run from services/api with the WhatsApp environment loaded."""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

from app.connectors.whatsapp import (  # noqa: E402
    WhatsAppError,
    mask_phone,
    message_key,
    send_approval_buttons,
    send_text,
)

SETUP = {
    "WA_PHONE_NUMBER_ID": "Copy Phone number ID from WhatsApp → API Setup.",
    "WA_ACCESS_TOKEN": "Generate a token in WhatsApp → API Setup.",
    "WA_APP_SECRET": "Find App secret in App settings → Basic.",
    "WA_VERIFY_TOKEN": "Choose it locally and enter the same value in WhatsApp → Configuration.",
    "OWNER_WHATSAPP": "Use the owner's verified number from WhatsApp → API Setup → To.",
    "RETAILER_WHATSAPP": "Use the retailer's verified number from WhatsApp → API Setup → To.",
}


async def run(args: argparse.Namespace) -> bool:
    required = list(SETUP) if args.retailer else list(SETUP)[:-1]
    missing = [f"{key} is missing. {SETUP[key]}" for key in required if not os.getenv(key)]
    if missing:
        raise WhatsAppError("\n".join(missing))

    owner = os.environ["OWNER_WHATSAPP"]
    with args.log_file.open(encoding="utf-8") as source:
        source.seek(0, os.SEEK_END)
        message_id = await send_approval_buttons(
            owner, args.approval_id, "VaaniFlow SP2 • Synthetic order A-1042 • ₹12,900"
        )
        outbound_key = message_key(message_id)
        print(f"Meta accepted the send for {mask_phone(owner)}.", flush=True)
        if not args.outside_window:
            print(f"Tap Approve on {args.approval_id} to complete the test.", flush=True)

        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            line = source.readline()
            if not line:
                await asyncio.sleep(0.2)
                continue
            if "wa_delivery_failed " in line:
                event = json.loads(line.split("wa_delivery_failed ", 1)[1])
                if event.pop("message_key") == outbound_key:
                    print(f"Meta delivery failed {json.dumps(event)}", flush=True)
                    return args.outside_window and event["code"] == 131047
            if not args.outside_window and "wa_approval " in line:
                event = json.loads(line.split("wa_approval ", 1)[1])
                if event["approval_id"] == args.approval_id:
                    print(json.dumps(event), flush=True)
                    if args.retailer and event["decision"] == "approve":
                        retailer = os.environ["RETAILER_WHATSAPP"]
                        await send_text(retailer, "नमस्ते! यह वाणीफ्लो का परीक्षण संदेश है।")
                        print(
                            f"Meta accepted the Hindi text for {mask_phone(retailer)}.", flush=True
                        )
                    return event["decision"] == "approve"
    print("Timed out waiting for a matching webhook.", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-file", type=Path, required=True, help="Backend INFO log")
    parser.add_argument("--approval-id", default="AP-0007", help="Use a fresh ID for each retry")
    parser.add_argument("--timeout", type=int, default=300)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--outside-window", action="store_true")
    mode.add_argument("--retailer", action="store_true", help="Send to the verified retailer")
    try:
        return 0 if asyncio.run(run(parser.parse_args())) else 1
    except WhatsAppError as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Could not read the backend log ({exc.strerror}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

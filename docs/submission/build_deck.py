"""Fill the Build 2036 prototype template with VaaniFlow content and export a PDF.

Run from services/api:
  uv run --with python-pptx --with pillow python ../../docs/submission/build_deck.py

Inputs: the template in ~/Downloads, the screenshots next to this file (raw_*.png, whatsapp_*.png).
Every number on a slide is measured or marked as an estimate; see docs/SUBMISSION_PLAN.md section 6.
"""

import os
import subprocess
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
TEMPLATE = (
    Path.home() / "Downloads" / "Build 2036 _ Prototype Submission Deck Template.pptx"
)
OUT = HERE / "VaaniFlow_Prototype_Deck.pptx"
INK = RGBColor(0x1B, 0x22, 0x3C)
MUTED = RGBColor(0x55, 0x5B, 0x6E)
RED = RGBColor(0xD6, 0x00, 0x1C)
PANEL = RGBColor(0xF3, 0xF4, 0xF8)
LINE = RGBColor(0xC9, 0xCD, 0xD8)
URL = "https://vaaniflow-495548908906.asia-south1.run.app"
REPO = "https://github.com/meleo2125/vaaniflow"
VIDEO = os.getenv("VIDEO_URL", "")


def clear(slide) -> None:
    for shape in list(slide.shapes):
        if shape.shape_type != 13:  # keep the template picture (header band, footer)
            shape._element.getparent().remove(shape._element)


def text(slide, x, y, w, h, paragraphs, *, anchor=MSO_ANCHOR.TOP, fill=None, line=None):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if fill is None:
        box.fill.background()
    else:
        box.fill.solid()
        box.fill.fore_color.rgb = fill
    if line is None:
        box.line.fill.background()
    else:
        box.line.color.rgb = line
        box.line.width = Pt(0.75)
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = anchor
    frame.margin_left = frame.margin_right = Inches(0.08)
    frame.margin_top = frame.margin_bottom = Inches(0.04)
    for index, item in enumerate(paragraphs):
        if isinstance(item, str):
            item = (item, 11.5, False, INK)
        label, size, bold, color = item
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.alignment = PP_ALIGN.LEFT
        paragraph.space_after = Pt(3)
        run = paragraph.add_run()
        run.text = label
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
    return box


def heading(slide, label: str, sub: str | None = None) -> None:
    text(
        slide, 0.34, 1.0, 9.3, 0.42, [(label, 17, True, INK)], anchor=MSO_ANCHOR.MIDDLE
    )
    if sub:
        text(slide, 0.34, 1.38, 9.3, 0.3, [(sub, 10, False, MUTED)])


def picture(slide, path: Path, x, y, w, h) -> None:
    """Fit the image inside the box without stretching."""
    width, height = Image.open(path).size
    scale = min(w / width, h / height)
    pw, ph = width * scale, height * scale
    slide.shapes.add_picture(
        str(path),
        Inches(x + (w - pw) / 2),
        Inches(y + (h - ph) / 2),
        Inches(pw),
        Inches(ph),
    )
    frame = slide.shapes[-1]
    frame.line.color.rgb = LINE
    frame.line.width = Pt(0.75)


def card(slide, x, y, w, h, title, body, *, size=11.5):
    text(
        slide,
        x,
        y,
        w,
        h,
        [(title, 12.5, True, INK), (body, size, False, MUTED)],
        fill=PANEL,
    )


def arrow(slide, x, y, w=0.22, h=0.22):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(h)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = RED
    shape.line.fill.background()
    shape.shadow.inherit = False


def shrink(path: Path, name: str, width: int = 1600) -> Path:
    target = HERE / "_deck" / name
    target.parent.mkdir(exist_ok=True)
    image = Image.open(path).convert("RGB")
    image = image.resize((width, int(image.height * width / image.width)))
    image.save(target, quality=88)
    return target


def build() -> None:
    deck = Presentation(str(TEMPLATE))
    slides = list(deck.slides)

    # 1 Title
    for shape in slides[0].shapes:
        if not shape.has_text_frame:
            continue
        label = shape.text_frame.text
        value = {
            "Team Name :": "Team Name : Context Overflow",
            "Team Leader Name :": "Team Leader Name : Mukesh Prajapat",
            "Problem Statement :": "Problem Statement : PS 02 · Voice-Driven Agentic Workflow Automation",
        }.get(label.strip())
        if value:
            for run in shape.text_frame.paragraphs[0].runs[1:]:
                run.text = ""
            shape.text_frame.paragraphs[0].runs[0].text = value
    text(
        slides[0],
        0.44,
        5.0,
        9.3,
        0.3,
        [("VaaniFlow: say it, and it's done.", 12.5, True, RED)],
    )

    # 2 Brief
    s = slides[1]
    clear(s)
    heading(
        s, "VaaniFlow turns one spoken instruction into a finished, audited transaction"
    )
    text(
        s,
        0.34,
        1.5,
        5.3,
        3.8,
        [
            ("What we built", 12.5, True, RED),
            "A field sales rep speaks an order in Hinglish or Tanglish. Gemini Live understands the "
            "speech and proposes tool calls. Our engine, not the model, validates stock, price, credit "
            "and duplicates, has the rep confirm by read-back, asks the owner on WhatsApp when a rule "
            "is breached, commits idempotently, and re-reads the record before the agent says it is done.",
            ("Who it helps", 12.5, True, RED),
            "FMCG distributor reps taking orders at noisy retailer counters, and the owners who today "
            "re-key scribbled orders and chase wrong SKUs and credit breaches after dispatch.",
            ("The rule that shapes everything", 12.5, True, RED),
            "Gemini never writes to a system of record. It proposes; the engine disposes. Every write is "
            "idempotent, reversible and in the trace.",
        ],
    )
    picture(
        s, shrink(HERE / "raw_rep_credit.png", "rep_credit.jpg"), 5.8, 1.55, 3.85, 2.4
    )
    text(
        s,
        5.8,
        4.0,
        3.85,
        1.2,
        [
            (
                "Live prototype: credit above the limit stops the order and asks the owner.",
                9,
                False,
                MUTED,
            ),
            (URL.replace("https://", "") + "/rep", 9, True, INK),
        ],
    )

    # 3 Opportunity
    s = slides[2]
    clear(s)
    heading(s, "How different it is, how it solves the problem, and what is unique")
    card(
        s,
        0.34,
        1.5,
        3.0,
        3.75,
        "How is it different?",
        "Most voice tools stop at a transcript, an answer or one API call.\n\n"
        "Today WhatsApp voice notes and notebooks still need a person to re-key every order.\n\n"
        "VaaniFlow carries the instruction all the way: validate, apply policy, escalate exceptions, "
        "confirm back, and undo if needed.",
    )
    card(
        s,
        3.5,
        1.5,
        3.0,
        3.75,
        "How does it solve the problem?",
        "1  Rep speaks in their own Hinglish mix.\n"
        "2  Engine checks stock, price, credit and duplicates.\n"
        "3  Agent reads the order back; the rep can cut in and correct it.\n"
        "4  Clean orders commit; exceptions go to the owner on WhatsApp.\n"
        "5  Owner and retailer get a WhatsApp message.\n"
        '6  "Wapas karo" reverses the order with ledger entries.',
    )
    card(
        s,
        6.66,
        1.5,
        3.0,
        3.75,
        "USP",
        "Glass-box trace: every step, who acted (agent, rule, human) and how long it took.\n\n"
        "Risk tiers: auto, read-back, owner approval or blocked, from rules stored as data.\n\n"
        "Asks instead of guessing: an unclear product or an item the catalog lacks is questioned, "
        "never committed.\n\n"
        "Action Packs: swap the workflow without rewriting the engine.",
    )

    # 4 Features
    s = slides[3]
    clear(s)
    heading(s, "Features built and running on the deployed service")
    features = [
        (
            "Native voice",
            "Gemini Live audio in and out, barge-in, spoken corrections mid-sentence.",
        ),
        (
            "Hinglish matching",
            "Shops and products matched across Latin, Devanagari and Tamil spellings; sizes and units understood.",
        ),
        (
            "Checks before booking",
            "Stock, price, duplicate and credit rules run on every draft, from pack data.",
        ),
        (
            "Risk tiers",
            "Auto, read-back, owner approval or blocked. Thresholds live in the Action Pack.",
        ),
        (
            "Asks, never guesses",
            "Unclear atta size, unknown brand or unstocked item: one short question.",
        ),
        (
            "Undo and audit",
            "Reversal entries, never deletes. An idempotency key blocks duplicate orders.",
        ),
        (
            "WhatsApp approvals",
            "Owner taps Approve or Reject; the owner gets a receipt and the retailer a confirmation.",
        ),
        (
            "Glass-box trace + ERP",
            "Story and technical log per order; DistroOS shows the booked order, stock and credit live.",
        ),
    ]
    for index, (title, body) in enumerate(features):
        col, row = index % 4, index // 4
        card(s, 0.34 + col * 2.35, 1.5 + row * 1.8, 2.25, 1.7, title, body, size=11)
    text(
        s,
        0.34,
        5.0,
        9.3,
        0.35,
        [
            (
                "Portable by design: Action Pack = tool contracts + policy rules + approval matrix + local vocabulary. "
                "Distributor Orders is live; Delivery & COD and an ops agent pack are in the repo.",
                9,
                False,
                MUTED,
            )
        ],
    )

    # 5 Process flow
    s = slides[4]
    clear(s)
    heading(s, "Process flow: one spoken order, end to end")
    steps = [
        ("Speak", "Rep, in Hinglish"),
        ("Understand", "Gemini Live proposes tool calls"),
        ("Ground", "Shop and SKUs matched to master data"),
        ("Validate", "Stock, price, credit, duplicate"),
        ("Read back", "Rep confirms or corrects"),
        ("Commit", "Order, ledger, stock. Idempotent"),
        ("Confirm", "Voice to rep, WhatsApp to owner and retailer"),
    ]
    for index, (title, body) in enumerate(steps):
        x = 0.34 + index * 1.33
        text(
            s,
            x,
            1.6,
            1.15,
            1.35,
            [(f"{index + 1}  {title}", 11.5, True, INK), (body, 10, False, MUTED)],
            fill=PANEL,
        )
        if index < len(steps) - 1:
            arrow(s, x + 1.16, 2.15, 0.17, 0.2)
    card(
        s,
        0.34,
        3.2,
        3.0,
        1.95,
        "Unsure or ambiguous?",
        'Only the doubtful slot is re-asked: "Kaunsa atta: 5, 10 ya 20 kg?". Items the catalog does not stock are refused, not substituted.',
    )
    card(
        s,
        3.5,
        3.2,
        3.0,
        1.95,
        "Out of policy? A human decides",
        "Credit above the limit becomes a held order and a WhatsApp approval request. Approve books it; Reject tells the rep. No answer in 2 hours: it expires.",
    )
    card(
        s,
        6.66,
        3.2,
        3.0,
        1.95,
        "Correction and undo",
        'Before commit, "nahi, atta 25 bag" edits the draft in place. After commit, "wapas karo" posts reversal entries. Nothing is deleted.',
    )

    # 6 Screens (replaces the optional wireframes with real captures)
    s = slides[5]
    clear(s)
    heading(
        s,
        "Rep screen: the first draft, then the credit gate",
        "Captured from the deployed service, not mock-ups.",
    )
    picture(
        s, shrink(HERE / "raw_rep_draft.png", "rep_draft.jpg"), 0.34, 1.75, 4.55, 2.84
    )
    picture(
        s, shrink(HERE / "raw_rep_credit.png", "rep_credit.jpg"), 5.1, 1.75, 4.55, 2.84
    )
    text(
        s,
        0.34,
        4.65,
        4.55,
        0.6,
        [
            (
                '"Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do." Total Rs 5,760; credit within the limit, read-back asked.',
                9,
                False,
                MUTED,
            )
        ],
    )
    text(
        s,
        5.1,
        4.65,
        4.55,
        0.6,
        [
            (
                '"Nahi, atta 25 bag." The draft edits in place: Rs 12,900, credit Rs 46,500 over a Rs 40,000 limit, owner approval needed (T2).',
                9,
                False,
                MUTED,
            )
        ],
    )

    # 7 Architecture
    s = slides[6]
    clear(s)
    heading(s, "Architecture: Gemini proposes, our engine disposes")
    boxes = [
        (0.34, "Rep device", "React web app\nMic, speaker\nTyped fallback"),
        (2.2, "Gateway", "Cloud Run, FastAPI\nWebSocket, auth\nSession limits"),
        (
            4.06,
            "Voice agent",
            "Gemini Live on Vertex AI\nNative audio, barge-in\nParallel tool calls",
        ),
        (
            5.92,
            "Order engine",
            "Validate, policy, tiers\nRead-back gate\nCommit, undo, approvals\nTrace events",
        ),
        (
            7.78,
            "Systems",
            "DistroOS (Firestore)\nWhatsApp Cloud API\nTally or Zoho (next)",
        ),
    ]
    for x, title, body in boxes:
        text(
            s,
            x,
            1.6,
            1.72,
            1.75,
            [(title, 10.5, True, INK), (body, 8.5, False, MUTED)],
            fill=PANEL,
        )
    for x in (2.06, 3.92, 5.78, 7.64):
        arrow(s, x, 2.35, 0.15, 0.2)
    card(
        s,
        0.34,
        3.55,
        4.55,
        1.6,
        "Trust rule",
        "Gemini never writes to a system of record. It proposes a tool call; the engine validates it against policy, "
        "asks for confirmation or approval, commits it idempotently, then re-reads the record before the agent says it is done.",
    )
    card(
        s,
        5.1,
        3.55,
        4.55,
        1.6,
        "Owner on WhatsApp",
        "Held orders wait in Firestore. The owner's Approve or Reject arrives on a signed webhook, books or releases the "
        "order, and the rep's open session is told. Secrets live in Secret Manager.",
    )

    # 8 Technologies
    s = slides[7]
    clear(s)
    heading(s, "Technologies used")
    groups = [
        (
            "AI and agent",
            "Gemini 3.8 Live (Live API) on Vertex AI, native audio\nFunction calling with typed tool contracts\nADK for the read-only ops agent",
        ),
        (
            "Backend and data",
            "Python 3.12, FastAPI, WebSockets, Pydantic\nCloud Run (asia-south1)\nFirestore: orders, ledger, stock, approvals, trace",
        ),
        (
            "Messaging",
            "WhatsApp Business Cloud API\nSigned webhooks for Approve and Reject\nOwner receipt and retailer confirmation",
        ),
        (
            "Client",
            "React, TypeScript, Vite\nWeb Audio with AudioWorklet\n16 kHz PCM in, 24 kHz audio out",
        ),
        (
            "Matching",
            "Phonetic and spelling-folded matching across scripts\nSize and unit parsing\nModel proposes, engine verifies",
        ),
        (
            "Security and trust",
            "Secret Manager, least-privilege service account\nSession limits for the public demo\nAppend-only audit trail, spoken read-back before any write",
        ),
    ]
    for index, (title, body) in enumerate(groups):
        col, row = index % 3, index // 3
        card(s, 0.34 + col * 3.16, 1.5 + row * 1.9, 3.0, 1.8, title, body, size=11)

    # 9 Cost (estimate)
    s = slides[8]
    clear(s)
    heading(s, "Estimated implementation cost (model, to be validated in a pilot)")
    text(
        s,
        0.34,
        1.5,
        4.4,
        2.2,
        [
            ("Per completed order (estimate)", 12.5, True, RED),
            "Gemini 3.8 Live voice, about 1 minute, 4 turns: Rs 3.6",
            "Cloud Run, Firestore, logs, one WhatsApp message: Rs 1.0",
            ("Total: about Rs 4.6 per order", 11, True, INK),
            (
                "Even at three times the voice cost an order stays near Rs 16, below the assumed manual Rs 17.",
                9,
                False,
                MUTED,
            ),
        ],
        fill=PANEL,
    )
    text(
        s,
        4.9,
        1.5,
        4.75,
        2.2,
        [
            ("Assumptions to check in a pilot", 12.5, True, RED),
            "30 orders per rep per day, 26 days a month",
            "Rep Rs 25,000 and back office Rs 18,000 a month",
            "Manual rework 4% of orders against 1% with VaaniFlow, Rs 250 each",
            "Owner approval on 10% of orders",
        ],
        fill=PANEL,
    )
    text(
        s,
        0.34,
        3.9,
        9.3,
        1.3,
        [
            (
                "This is a model, not a measurement. The prototype records cost per order in the trace once billing data is attached; "
                "nothing on this slide is claimed as measured. Prototype cloud spend is expected to stay under USD 100.",
                9.5,
                False,
                MUTED,
            )
        ],
    )

    # 10 Snapshots
    s = slides[9]
    clear(s)
    heading(
        s,
        "Snapshots of the prototype",
        "The order story and the DistroOS ERP the engine writes to, from the deployed service.",
    )
    picture(s, shrink(HERE / "raw_trace.png", "trace.jpg"), 0.34, 1.75, 4.55, 2.84)
    picture(s, shrink(HERE / "raw_erp.png", "erp.jpg"), 5.1, 1.75, 4.55, 2.84)
    text(
        s,
        0.34,
        4.65,
        4.55,
        0.6,
        [
            (
                "Story view: heard, checked, owner, booked, told. Order A-1042 was booked after the owner approved, then undone.",
                9,
                False,
                MUTED,
            )
        ],
    )
    text(
        s,
        5.1,
        4.65,
        4.55,
        0.6,
        [
            (
                "DistroOS: booked orders, approvals waiting, retailers over their credit limit, live from Firestore.",
                9,
                False,
                MUTED,
            )
        ],
    )

    # 11 Performance
    s = slides[10]
    clear(s)
    heading(s, "Prototype performance report")
    rows = [
        (
            "First audio, real microphone",
            "614 ms median from speech end; 1,330 ms from the last voiced chunk (includes the 700 ms silence wait). 11 replied turns in one 74 s session, local machine to AI Studio (D-22).",
        ),
        (
            "Engine decision time",
            "Validate and read-back finished within 110 ms of the transcript in a deployed run (trace of order A-1042).",
        ),
        (
            "Scripted golden path",
            "Passed on the deployed service: draft Rs 5,760, credit flagged at Rs 46,500 over Rs 40,000, approval, order booked, stock 175 and 70, undo restores 200, 80 and Rs 33,600.",
        ),
        (
            "Rep's first word to order booked",
            "23 s for the typed run including the owner's approval, from the trace.",
        ),
        (
            "Automated tests",
            "1,108 passing, including matching, policy, undo and approval races.",
        ),
        (
            "Not yet measured",
            "Line-item accuracy in real bazaar noise, automation rate over many orders, cost per order from billing. These are the pilot's first targets.",
        ),
    ]
    for index, (label, body) in enumerate(rows):
        col, row = index % 2, index // 2
        card(s, 0.34 + col * 4.7, 1.5 + row * 1.25, 4.6, 1.17, label, body, size=10.5)

    # 12 Future
    s = slides[11]
    clear(s)
    heading(s, "Additional details and future development")
    text(
        s,
        0.34,
        1.5,
        9.3,
        3.7,
        [
            ("Reviewers' feedback, now our roadmap", 12.5, True, RED),
            "1  Validate phonetic Hinglish and Tanglish product matching in real noisy kirana markets, with a labelled utterance set scored in CI and a gate of zero wrong commits.",
            "2  Connect live ERP endpoints (Tally, Zoho) through the existing connector interface instead of the DistroOS mock.",
            "3  Track the zero-wrong-customer commit rate in a pilot with real reps.",
            ("Next engineering steps", 12.5, True, RED),
            "Session resumption for long Live sessions. Model-first product choice with the engine verifying the id (already available behind a setting). Structured product attributes generated at seed time. A second Action Pack in production (Delivery & COD).",
            ("Honest limits today", 12.5, True, RED),
            "Data is synthetic. Tamil vocabulary was added by ear and needs a native speaker's review. Typed rehearsals do not replace noisy real-voice trials.",
        ],
    )

    # 13 Links
    s = slides[12]
    clear(s)
    heading(s, "GitHub and demo video")
    links = [
        ("Working prototype", URL + "/rep"),
        ("Public GitHub repository", REPO),
        ("Demo video (1 to 2 minutes)", VIDEO or "Link added after upload"),
    ]
    for index, (label, link) in enumerate(links):
        text(
            s,
            0.34,
            1.6 + index * 1.2,
            9.3,
            1.0,
            [(label, 12.5, True, RED), (link, 12, True, INK)],
            fill=PANEL,
        )

    # 14 PS 02 requirements
    s = slides[13]
    clear(s)
    heading(s, "How the prototype meets the PS 02 requirements")
    reqs = [
        (
            "Turn-taking and correction",
            "Rep cuts in during the read-back; the draft edits in place.",
        ),
        (
            "Real backend action",
            "Order, ledger and stock are written in Firestore; WhatsApp messages are sent for real.",
        ),
        (
            "Exception with a human",
            "Credit above the limit holds the order until the owner approves on WhatsApp.",
        ),
        (
            "Visible latency and actions",
            "Story and technical log per order, with who acted and how long each step took.",
        ),
        (
            "Languages and noise",
            "Hinglish live. Tamil product names and numbers added; noisy-market validation is the next pilot step.",
        ),
        ("Portability", "Swappable YAML Action Packs: same engine, new workflow."),
    ]
    for index, (label, body) in enumerate(reqs):
        col, row = index % 2, index // 2
        card(s, 0.34 + col * 4.7, 1.5 + row * 1.25, 4.6, 1.17, label, body, size=11.5)

    deck.save(str(OUT))
    subprocess.run(
        [
            "soffice",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(HERE),
            str(OUT),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    print("saved", OUT.with_suffix(".pdf"))


if __name__ == "__main__":
    build()

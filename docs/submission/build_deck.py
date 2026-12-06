"""Update the submitted idea deck into the prototype deck and export a PDF.

Source: ~/Downloads/Context_Overflow_Idea_Submission(1).pptx (the deck we submitted at the idea stage).
Existing slides keep their design; claims the prototype does not support are corrected, the wireframes
become real captures, and four slides are added (snapshots, performance, future, links).

Run from services/api:
  VIDEO_URL=<link> uv run --with python-pptx --with pillow python ../../docs/submission/build_deck.py
"""

import io
import os
import subprocess
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
SOURCE = Path.home() / "Downloads" / "Context_Overflow_Idea_Submission(1).pptx"
OUT = HERE / "VaaniFlow_Prototype_Deck.pptx"
INK = RGBColor(0x0F, 0x12, 0x26)
LIME = RGBColor(0xC7, 0xF4, 0x32)
PANEL = RGBColor(0xF3, 0xF4, 0xF8)
MUTED = RGBColor(0x4A, 0x4F, 0x63)
URL = "https://vaaniflow-495548908906.asia-south1.run.app"
REPO = "https://github.com/meleo2125/vaaniflow"
VIDEO = os.getenv("VIDEO_URL", "")


def set_text(slide, shape_index: int, paragraph: int, value: str) -> None:
    """Replace one paragraph's text, keeping the first run's formatting."""
    paragraph_ = list(slide.shapes)[shape_index].text_frame.paragraphs[paragraph]
    runs = paragraph_.runs
    runs[0].text = value
    for run in runs[1:]:
        run.text = ""


def box(slide, x, y, w, h, paragraphs, *, fill=None, color=INK):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if fill is not None:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.margin_left = frame.margin_right = Inches(0.1)
    frame.margin_top = frame.margin_bottom = Inches(0.06)
    for index, (label, size, bold, tone) in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.space_after = Pt(3)
        run = paragraph.add_run()
        run.text = label
        run.font.name = "Arial"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = tone or color
    return shape


def title(slide, label: str) -> None:
    box(slide, 0.35, 0.62, 9.3, 0.45, [(label, 16, True, INK)])


def card(slide, x, y, w, h, head, body, *, size=11):
    box(slide, x, y, w, h, [(head, 11.5, True, INK), (body, size, False, MUTED)], fill=PANEL)


def banner(slide, x, y, w, h, label):
    box(slide, x, y, w, h, [(label, 11, True, LIME)], fill=INK)


def picture(slide, path: Path, x, y, w, h) -> None:
    image = Image.open(path).convert("RGB")
    scale = min(w / image.width, h / image.height)
    image = image.resize(
        (int(image.width * scale * 150 / 2.5), int(image.height * scale * 150 / 2.5))
    )
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88)
    buffer.seek(0)
    width, height = image.width / 150 * 2.5, image.height / 150 * 2.5
    slide.shapes.add_picture(
        buffer,
        Inches(x + (w - width) / 2),
        Inches(y + (h - height) / 2),
        Inches(width),
        Inches(height),
    )


def new_slide(deck, background: bytes):
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.add_picture(io.BytesIO(background), 0, 0, deck.slide_width, deck.slide_height)
    return slide


def build() -> None:
    deck = Presentation(str(SOURCE))
    s = list(deck.slides)
    background = next(sh for sh in s[1].shapes if sh.shape_type == 13).image.blob

    # 2 Brief
    set_text(s[1], 1, 0, "Brief about the prototype: speak once, the transaction is done")

    # 4 Features: only what is built
    set_text(
        s[3],
        21,
        0,
        "Only the doubtful number, size or name is re-asked. An item the catalog lacks is refused, never swapped.",
    )
    set_text(
        s[3],
        29,
        0,
        "Owner approves with one tap on WhatsApp; owner and retailer get confirmations.",
    )
    set_text(s[3], 32, 0, "Glass-box trace + time saved")
    set_text(
        s[3],
        33,
        0,
        "Each step, who acted, its latency and every human gate, live, with time saved against typing by hand.",
    )
    set_text(s[3], 20, 0, "Targeted re-ask")

    # 5 Process flow
    set_text(s[4], 22, 1, "Re-ask only the doubtful slot, e.g. “kaunsa atta: 5, 10 ya 20 kg?”")
    set_text(s[4], 25, 1, "Owner gets a WhatsApp message with Approve and Reject buttons.")
    set_text(s[4], 30, 1, "Agent tells the rep that the order was not approved.")

    # 6 Wireframes become real screens
    keep = [sh for sh in s[5].shapes if sh.shape_type == 13]
    heading = next(
        sh
        for sh in s[5].shapes
        if sh.has_text_frame and sh.text_frame.text.startswith("Wireframes")
    )
    for shape in list(s[5].shapes):
        if shape not in keep and shape is not heading:
            shape._element.getparent().remove(shape._element)
    heading.text_frame.paragraphs[0].runs[
        0
    ].text = "Screens: the first draft, then the credit gate (captured from the deployed prototype)"
    for run in heading.text_frame.paragraphs[0].runs[1:]:
        run.text = ""
    picture(s[5], HERE / "raw_rep_draft.png", 0.35, 1.2, 4.55, 2.85)
    picture(s[5], HERE / "raw_rep_credit.png", 5.1, 1.2, 4.55, 2.85)
    box(
        s[5],
        0.35,
        4.15,
        4.55,
        1.0,
        [
            (
                "“Sharma ji ke yahan 8 bag das kilo atta aur 10 case Parle-G likh do.” Total Rs 5,760, credit within the limit, read-back asked.",
                10.5,
                False,
                MUTED,
            )
        ],
    )
    box(
        s[5],
        5.1,
        4.15,
        4.55,
        1.0,
        [
            (
                "“Nahi, atta 25 bag.” The draft edits in place: Rs 12,900, credit Rs 46,500 over a Rs 40,000 limit, owner approval needed.",
                10.5,
                False,
                MUTED,
            )
        ],
    )

    # 7 Architecture
    set_text(s[6], 12, 1, "Mic, speaker, typed fallback")
    set_text(s[6], 14, 0, "Gemini Live API (raw client)")
    set_text(
        s[6],
        25,
        0,
        "Observability. Every engine step is a trace event in Firestore, shown live in the Story view and the technical log: who acted, latency, human gates.",
    )

    # 8 Technologies
    set_text(s[7], 5, 2, "Gemini Live served through Vertex AI on Google Cloud")
    set_text(s[7], 17, 3, "Typed fallback when the mic is not available")
    set_text(s[7], 20, 0, "Ops and delivery")
    set_text(s[7], 21, 0, "Cloud Logging, Cloud Build")
    set_text(s[7], 21, 1, "GitHub for source and issues")

    # 11 PS 02 requirements
    set_text(s[10], 1, 0, "How the prototype meets the PS 02 demo requirements")
    table = next(sh for sh in s[10].shapes if sh.has_table).table
    table.cell(2, 0).text_frame.paragraphs[0].runs[0].text = "More than one language"
    table.cell(2, 1).text_frame.paragraphs[0].runs[
        0
    ].text = "Hinglish order live; Tamil and Tanglish product names and numbers are understood"
    table.cell(2, 2).text_frame.paragraphs[0].runs[
        0
    ].text = "Matching across Latin, Devanagari and Tamil"
    table.cell(5, 2).text_frame.paragraphs[0].runs[
        0
    ].text = "Per-step ms and time saved in the Story view"
    note = next(
        sh for sh in s[10].shapes if sh.has_text_frame and sh.text_frame.text.startswith("Targets")
    )
    note.text_frame.paragraphs[0].runs[0].text = (
        "Measured so far: first audio 614 ms median (real mic, 11 turns). Not yet measured: line-item accuracy "
        "in real bazaar noise and automation rate; both are the first pilot targets."
    )
    for run in note.text_frame.paragraphs[0].runs[1:]:
        run.text = ""

    for shape in list(s[10].shapes):
        if shape.has_text_frame and shape.text_frame.text.startswith("Build plan"):
            shape._element.getparent().remove(shape._element)

    # New slides: snapshots, performance, future, links
    snap = new_slide(deck, background)
    title(snap, "Snapshots of the prototype")
    picture(snap, HERE / "raw_trace.png", 0.35, 1.15, 4.55, 2.85)
    picture(snap, HERE / "raw_erp.png", 5.1, 1.15, 4.55, 2.85)
    box(
        snap,
        0.35,
        4.05,
        4.55,
        0.7,
        [
            (
                "Story view: heard, checked, owner, booked, told. Order A-1042 was booked after the owner approved, then undone.",
                10.5,
                False,
                MUTED,
            )
        ],
    )
    box(
        snap,
        5.1,
        4.05,
        4.55,
        0.7,
        [
            (
                "DistroOS, the ERP the engine writes to: booked orders, approvals waiting, retailers over credit limit, live.",
                10.5,
                False,
                MUTED,
            )
        ],
    )
    banner(
        snap,
        0.35,
        4.8,
        9.3,
        0.4,
        "Deployed on Google Cloud Run: " + URL.replace("https://", "") + "/rep",
    )

    perf = new_slide(deck, background)
    title(perf, "Prototype performance report")
    rows = [
        (
            "First audio, real microphone",
            "614 ms median from speech end; 1,330 ms from the last voiced chunk (includes the 700 ms silence wait). 11 replied turns, one 74 s session, local machine to AI Studio (D-22).",
        ),
        (
            "Engine decision time",
            "Validate and read-back finished within 110 ms of the transcript in a deployed run (order A-1042 trace).",
        ),
        (
            "Scripted golden path",
            "Passed on the deployed service: draft Rs 5,760, credit flagged at Rs 46,500 over Rs 40,000, approval, order booked, stock 175 and 70, undo restores 200, 80 and Rs 33,600.",
        ),
        (
            "Rep's first word to order booked",
            "23 s in the typed run, including the owner's approval, from the trace.",
        ),
        (
            "Automated tests",
            "1,100+ passing: matching, policy, undo, approval races, public-session limits.",
        ),
        (
            "Not yet measured",
            "Line-item accuracy in real bazaar noise, automation rate over many orders, cost per order from billing. These are the pilot's first targets.",
        ),
    ]
    for index, (head, body) in enumerate(rows):
        card(
            perf,
            0.35 + (index % 2) * 4.7,
            1.2 + (index // 2) * 1.35,
            4.6,
            1.25,
            head,
            body,
            size=10,
        )

    future = new_slide(deck, background)
    title(future, "Additional details and future development")
    card(
        future,
        0.35,
        1.2,
        4.6,
        1.9,
        "From the reviewers' feedback",
        "1  Validate phonetic Hinglish and Tanglish matching in real noisy kirana markets, scored in CI with a gate of zero wrong commits.\n2  Connect live ERP endpoints (Tally, Zoho) through the existing connector interface.\n3  Track the zero-wrong-customer commit rate in a pilot with real reps.",
        size=10,
    )
    card(
        future,
        5.05,
        1.2,
        4.6,
        1.9,
        "Next engineering steps",
        "Session resumption for long Live sessions. Model-first product choice with the engine verifying the id (already available behind a setting). Structured product attributes generated at seed time. Delivery & COD as a second production pack.",
        size=10,
    )
    card(
        future,
        0.35,
        3.25,
        9.3,
        1.1,
        "Honest limits today",
        "All data is synthetic. Tamil vocabulary was added by ear and needs a native speaker's review. Typed rehearsals do not replace noisy real-voice trials. The cost figures are a model, not billing data.",
        size=10,
    )
    banner(
        future,
        0.35,
        4.5,
        9.3,
        0.5,
        "Gemini never writes to a system of record. That rule is the product; everything above keeps it.",
    )

    links = new_slide(deck, background)
    title(links, "GitHub and demo video")
    for index, (head, link) in enumerate(
        [
            ("Working prototype", URL + "/rep"),
            ("Public GitHub repository", REPO),
            ("Demo video (1 to 2 minutes)", VIDEO or "Link added after upload"),
        ]
    ):
        box(
            links,
            0.35,
            1.3 + index * 1.1,
            9.3,
            0.95,
            [(head, 11, True, MUTED), (link, 14, True, INK)],
            fill=PANEL,
        )

    # Move the four new slides before the closing slide
    ids = deck.slides._sldIdLst
    entries = list(ids)
    closing = entries[11]
    for entry in entries[12:]:
        ids.remove(entry)
        closing.addprevious(entry)

    deck.save(str(OUT))
    subprocess.run(
        ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(HERE), str(OUT)],
        check=True,
        capture_output=True,
        timeout=240,
    )
    print("saved", OUT.with_suffix(".pdf"))


if __name__ == "__main__":
    build()

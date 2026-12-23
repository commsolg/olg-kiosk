#!/usr/bin/env python3
"""
OLG Kiosk bulletin bot.

Runs every morning on GitHub (see .github/workflows/bulletin-bot.yml):
  1. Removes events from events.js that have already ended.
  2. Checks DiscoverMass for a new bulletin. If there is none, it stops here.
  3. Reads the new bulletin with AI, crops the flyers, and adds or updates events.

AI service, whichever secret is set: OPENROUTER_API_KEY (free models, sign in with
GitHub, no phone or card), GEMINI_API_KEY (Google's free tier), or ANTHROPIC_API_KEY (paid Claude).

Plain-English instructions for people: automation/HOW-IT-WORKS.md
"""
import argparse
import base64
import datetime as dt
import hashlib
import html
import io
import json
import os
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
EVENTS_JS = ROOT / "events.js"
STATE_FILE = ROOT / "automation" / "state.json"
RUNTIME_JS = ROOT / "automation" / "events_runtime.js"

TZ = ZoneInfo("America/Chicago")
PARISH_PAGE = os.environ.get("BULLETIN_PAGE") or "https://discovermass.com/church/our-lady-of-guadalupe-helotes-tx/"
AI_MODEL = (os.environ.get("AI_MODEL") or "").strip()  # optional override, e.g. "gemini-flash-latest"
# A weekly item like "Thursday Adoration" is dropped if no bulletin has mentioned it for this many days.
RECURRING_STALE_DAYS = int(os.environ.get("RECURRING_STALE_DAYS") or 35)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0 Safari/537.36 OLG-Kiosk-Bot (comms@olghelotes.org)",
}
RENDER_DPI = 220
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

FILE_HEADER = """/*
 * Parish events for the kiosk homepage and the Events page.
 * Updated automatically by the bulletin bot every morning (see automation/HOW-IT-WORKS.md).
 * You can also edit this file by hand on GitHub. Each event needs an "endsAt" time,
 * for example "2026-12-20T22:00:00-06:00"; it disappears from the screens after that time.
 */
"""


class BotError(Exception):
    """A problem a person should read about. The message is shown in the GitHub email."""


class KeyProblem(BotError):
    """The AI key is missing or refused: no point trying other pages or models."""


AI_REQUESTS = 0
AI_REQUEST_BUDGET = int(os.environ.get("AI_REQUEST_BUDGET") or 45)  # OpenRouter free tier allows 50 a day
# Stop asking the AI after this many minutes so the run always finishes and saves its report
# (GitHub stops a run at 30 minutes).
AI_DEADLINE = None
AI_MINUTES = float(os.environ.get("AI_MINUTES") or 15)
MODEL_STRIKES = {}  # models that were busy or failed; skipped after two strikes in one run
NO_JSON_MODE = set()  # models that refuse the strict-JSON setting


def time_left():
    import time
    return AI_DEADLINE is None or time.monotonic() < AI_DEADLINE


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- events.js

HIDDEN_FILE = ROOT / "automation" / "hidden-events.json"
HIDDEN = []  # events the staff removed on purpose: [{"id": ..., "title": ...}]

NODE_READER = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const window = {};
const document = { getElementById: () => null, currentScript: null };
new Function('window', 'document', src)(window, document);
const m = src.match(/hiddenEventIds\s*=\s*new Set\(\s*(\[[\s\S]*?\])\s*\)/);
process.stdout.write(JSON.stringify({en: window.OLG_EVENTS || [], es: window.OLG_EVENT_ES || {},
                                     hidden: m ? JSON.parse(m[1]) : []}));
"""


def _literal(text, name):
    """The JSON value written right after `window.NAME =`, however it is laid out."""
    m = re.search(r"window\.%s\s*=\s*" % name, text)
    if not m:
        return None
    return json.JSONDecoder().raw_decode(text, m.end())[0]


def read_events():
    """Read events.js the way a browser would, so edits made by hand or by ChatGPT (extra code,
    a list of hidden events, small patches) are kept when the bot rewrites the file."""
    import subprocess
    text = EVENTS_JS.read_text(encoding="utf-8")
    try:
        literal_en = _literal(text, "OLG_EVENTS") or []
    except json.JSONDecodeError:
        literal_en = []
    data = None
    try:
        out = subprocess.run(["node", "-e", NODE_READER, str(EVENTS_JS)], capture_output=True,
                             text=True, timeout=60)
        if out.returncode == 0:
            data = json.loads(out.stdout)
        else:
            log("  Node could not run events.js: " + out.stderr.strip()[-300:])
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        log(f"  Node not available ({exc}); reading events.js as plain data")
    if data is None:
        try:
            data = {"en": literal_en, "es": _literal(text, "OLG_EVENT_ES") or {}, "hidden": []}
        except json.JSONDecodeError as exc:
            raise BotError(f"events.js has a typing mistake near line {exc.lineno}: {exc.msg}. "
                           "Fix it on GitHub (a missing comma or quote is the usual cause).") from exc
    if not isinstance(data.get("en"), list):
        raise BotError("events.js could not be read: the list of events (window.OLG_EVENTS) was not found.")
    # Remember events the staff hid, so the bot never brings them back.
    saved = json.loads(HIDDEN_FILE.read_text()) if HIDDEN_FILE.exists() else []
    known = {h["id"] for h in saved}
    titles = {e.get("id"): e.get("title", "") for e in literal_en if isinstance(e, dict)}
    for hid in data.get("hidden") or []:
        if hid not in known:
            saved.append({"id": hid, "title": titles.get(hid, "")})
            known.add(hid)
    HIDDEN[:] = saved
    if saved:
        HIDDEN_FILE.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    en = [e for e in data["en"] if isinstance(e, dict) and not is_hidden(e)]
    return en, data.get("es") or {}


def is_hidden(ev):
    if slug(ev.get("id") or "") in {h["id"] for h in HIDDEN}:
        return True
    words = _words(ev.get("title"))
    for h in HIDDEN:
        hw = _words(h.get("title"))
        if words and hw and len(words & hw) / len(words | hw) >= 0.6:
            return True
    return False


def hidden_note():
    names = [h["title"] or h["id"] for h in HIDDEN]
    if not names:
        return ""
    return ("\n\nThe parish staff removed these from the kiosk on purpose. Never include them, "
            "or the same event under another name: " + "; ".join(names))


def write_events(en, es):
    runtime = RUNTIME_JS.read_text(encoding="utf-8")
    body = (FILE_HEADER
            + "window.OLG_EVENTS = " + json.dumps(en, indent=2, ensure_ascii=False) + ";\n\n"
            + "window.OLG_EVENT_ES = " + json.dumps(es, indent=2, ensure_ascii=False) + ";\n\n"
            + runtime)
    EVENTS_JS.write_text(body, encoding="utf-8")


def parse_when(value):
    if not value:
        return None
    try:
        t = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=TZ)


def iso_local(value):
    """'2026-12-12T21:30' (Central) -> '2026-12-12T21:30:00-06:00'."""
    t = parse_when(value)
    return t.astimezone(TZ).isoformat(timespec="seconds") if t else None


def prune(en, es, now):
    kept, removed = [], []
    for e in en:
        ends = parse_when(e.get("endsAt"))
        stale = False
        if e.get("recurring") and not ends and e.get("lastSeen"):
            try:
                stale = (now.date() - dt.date.fromisoformat(e["lastSeen"])).days > RECURRING_STALE_DAYS
            except ValueError:
                pass
        if (ends and ends <= now) or stale:
            removed.append(e.get("title", e.get("id")))
        else:
            kept.append(e)
    ids = {e["id"] for e in kept}
    return kept, {k: v for k, v in es.items() if k in ids}, removed


MONTH_NAMES = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"], start=1)}


def _first_date(text, default_year):
    """The first date written in a card's date line, e.g. 'By Tuesday, December 22, 2026' -> Dec 22."""
    m = re.search(r"(january|february|march|april|may|june|july|august|september|october|november|december)"
                  r"\s+(\d{1,2})(?:\s*[–-]\s*\d{1,2})?(?:,?\s+(20\d\d))?", text, re.I)
    if not m:
        return None
    try:
        return dt.date(int(m.group(3) or default_year), MONTH_NAMES[m.group(1).lower()], int(m.group(2)))
    except ValueError:
        return None


def sort_events(en):
    """Order for the screens: dated events by date (deadlines by their deadline), weekly items last.
    Also writes "sortAt", which the Events page uses for its order."""
    for e in en:
        start = parse_when(e.get("startsAt")) or parse_when(e.get("endsAt"))
        shown = _first_date(e.get("date") or "", (start or dt.datetime.now(TZ)).year)
        if (e.get("recurring") and not e.get("endsAt")) or not shown:
            e["sortAt"] = None  # no date on the card (weekly or ongoing): list at the end
            continue
        if shown and start and shown != start.date():
            # sort by the date printed on the card ("By Tuesday, December 22" -> Dec 22)
            when = dt.datetime.combine(shown, dt.time(0, 0), tzinfo=TZ)
        else:
            when = start
        e["sortAt"] = when.isoformat(timespec="seconds") if when else None

    def key(e):
        when = parse_when(e.get("sortAt"))
        return (1 if when is None else 0, when or dt.datetime.max.replace(tzinfo=TZ), e.get("title", ""))
    return sorted(en, key=key)


# ------------------------------------------------------------- the bulletin

def _date_near(text, pos):
    best = None
    pattern = r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d\d)\b"
    for m in re.finditer(pattern, text, re.I):
        try:
            d = dt.date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
        except ValueError:
            continue
        dist = abs(m.start() - pos)
        if dist < 2500 and (best is None or dist < best[0]):
            best = (dist, d)
    return best[1] if best else None


def find_bulletin(today):
    r = requests.get(PARISH_PAGE, headers=HEADERS, timeout=60)
    r.raise_for_status()
    page = html.unescape(r.text)
    found = {}
    for m in re.finditer(r"(?:https?:)?//bulletins\.discovermass\.com/download\.php\?bulletin=[^\"'\s<>]+", page):
        url = m.group(0)
        url = "https:" + url if url.startswith("//") else url
        found.setdefault(url, _date_near(page, m.start()))
    if not found:
        raise BotError(f"No bulletin download link was found on {PARISH_PAGE}. "
                       "DiscoverMass may have changed their page.")
    dated = [(d, u) for u, d in found.items() if d]
    if dated:
        date, url = max(dated)
    else:  # no dates on the page: the first link is the current bulletin, dated the coming Sunday
        url = next(iter(found))
        date = today + dt.timedelta(days=(6 - today.weekday()) % 7)
    return url, date


def download_pdf(url):
    r = requests.get(url, headers=HEADERS, timeout=180)
    r.raise_for_status()
    if r.content[:5] == b"%PDF-":
        return r.content
    m = re.search(r"""(?:href|src)=["']([^"']+?\.pdf[^"']*)["']""", r.text, re.I)
    if m:
        r2 = requests.get(requests.compat.urljoin(r.url, html.unescape(m.group(1))), headers=HEADERS, timeout=180)
        if r2.content[:5] == b"%PDF-":
            return r2.content
    raise BotError(f"The bulletin link did not give a PDF file: {url}")


# --------------------------------------------------------- reading the PDF

def decode_qr(img):
    """Return [(text, (x0, y0, x1, y1) in image pixels)] for QR codes in a PIL image."""
    import cv2
    import numpy as np
    arr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    det = cv2.QRCodeDetector()
    out = []
    try:
        ok, texts, points, _ = det.detectAndDecodeMulti(arr)
    except cv2.error:
        ok, texts, points = False, [], None
    if ok and points is not None:
        for text, pts in zip(texts, points):
            if text:
                xs, ys = pts[:, 0], pts[:, 1]
                out.append((text.strip(), (float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max()))))
    return out


def analyze_pdf(pdf_bytes):
    import pdfplumber
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_bytes)
    scale = RENDER_DPI / 72
    pages = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pl:
        for i, p in enumerate(pl.pages):
            W, H = float(p.width), float(p.height)
            render = doc[i].render(scale=scale).to_pil().convert("RGB")
            sx, sy = render.width / W, render.height / H

            cands = []
            for im in p.images:
                x0, y0 = max(0.0, float(im["x0"])), max(0.0, float(im["top"]))
                x1, y1 = min(W, float(im["x1"])), min(H, float(im["bottom"]))
                if (x1 - x0) * (y1 - y0) < 0.03 * W * H:
                    continue
                if any(abs(a - x0) + abs(b - y0) + abs(c - x1) + abs(d - y1) < 12 for a, b, c, d in cands):
                    continue
                cands.append((x0, y0, x1, y1))
            cands = sorted(cands, key=lambda b: (round(b[1] / 40), b[0]))[:16]

            links = sorted({h["uri"].strip() for h in (p.hyperlinks or []) if h.get("uri")})

            qrs = {}
            for text, (a, b, c, d) in decode_qr(render):
                qrs.setdefault(text, (a / sx, b / sy, c / sx, d / sy))
            for (x0, y0, x1, y1) in cands:  # small QR codes read better when enlarged
                crop = render.crop((int(x0 * sx), int(y0 * sy), int(x1 * sx), int(y1 * sy)))
                crop = crop.resize((crop.width * 2, crop.height * 2))
                for text, (a, b, c, d) in decode_qr(crop):
                    qrs.setdefault(text, (x0 + a / 2 / sx, y0 + b / 2 / sy, x0 + c / 2 / sx, y0 + d / 2 / sy))

            pages.append({"n": i + 1, "w": W, "h": H, "render": render,
                          "cands": cands, "links": links,
                          "qrs": [{"url": u, "box": b} for u, b in qrs.items()]})
    return pages


def norm(box, page):
    x0, y0, x1, y1 = box
    return [round(x0 / page["w"] * 1000), round(y0 / page["h"] * 1000),
            round(x1 / page["w"] * 1000), round(y1 / page["h"] * 1000)]


def page_picture(page, max_side=1568):
    img = page["render"].copy()
    draw = ImageDraw.Draw(img)
    sx, sy = img.width / page["w"], img.height / page["h"]
    width = max(3, img.width // 400)
    for k, (x0, y0, x1, y1) in enumerate(page["cands"], start=1):
        draw.rectangle((x0 * sx, y0 * sy, x1 * sx, y1 * sy), outline=(220, 0, 0), width=width)
        draw.rectangle((x0 * sx, y0 * sy, x0 * sx + 70, y0 * sy + 34), fill=(220, 0, 0))
        draw.text((x0 * sx + 8, y0 * sy + 6), f"C{k}", fill=(255, 255, 255), font_size=24)
    for k, q in enumerate(page["qrs"], start=1):
        x0, y0, x1, y1 = q["box"]
        draw.rectangle((x0 * sx, y0 * sy, x1 * sx, y1 * sy), outline=(0, 90, 220), width=width)
        draw.text((x0 * sx, max(0, y0 * sy - 28)), f"Q{k}", fill=(0, 90, 220), font_size=24)
    img.thumbnail((max_side, max_side))
    return jpeg_b64(img)


def jpeg_b64(img, quality=80):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return base64.standard_b64encode(buf.getvalue()).decode()


def image_block(b64):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}}


# ------------------------------------------------------------ asking the AI

FLYER_SCHEMA = {
    "type": ["object", "null"],
    "description": "Where a PHOTOGRAPH that belongs to this event is (a picture only, never text, a flyer or a QR code). null = no photo.",
    "properties": {
        "page": {"type": "integer"},
        "candidate": {"type": ["string", "null"], "description": "A red box label like 'C2' if that box is exactly the photo."},
        "box": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                "description": "[x0, y0, x1, y1] on a 0-1000 scale of the page, if no red box fits."},
    },
    "required": ["page"],
}

EVENTS_TOOL = {
    "name": "submit_events",
    "description": "Submit the events found in this bulletin.",
    "input_schema": {
        "type": "object",
        "properties": {
            "events": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "Existing id if this is an existing event, else a new short slug like 'christmas-posada'."},
                        "existing": {"type": "boolean"},
                        "title": {"type": "string"}, "date": {"type": "string"}, "time": {"type": "string"},
                        "location": {"type": "string"}, "description": {"type": "string"},
                        "title_es": {"type": "string"}, "date_es": {"type": "string"}, "time_es": {"type": "string"},
                        "location_es": {"type": "string"}, "description_es": {"type": "string"},
                        "startsAt": {"type": "string", "description": "YYYY-MM-DDTHH:MM, Central time"},
                        "endsAt": {"type": ["string", "null"], "description": "YYYY-MM-DDTHH:MM, Central time. null only for recurring events with no end."},
                        "recurring": {"type": "boolean"},
                        "flyer": FLYER_SCHEMA,
                        "flyer_es": FLYER_SCHEMA,
                        "text_only": {"type": "boolean", "description": "true if the event has no photograph of its own (the bot makes a title card)"},
                        "qr": {
                            "type": ["object", "null"],
                            "properties": {"url": {"type": "string"}, "label": {"type": "string"}, "label_es": {"type": "string"}},
                            "required": ["url", "label", "label_es"],
                        },
                    },
                    "required": ["id", "existing", "title", "date", "time", "location", "description",
                                 "title_es", "date_es", "time_es", "location_es", "description_es",
                                 "startsAt", "endsAt", "recurring", "flyer", "flyer_es", "qr"],
                },
            },
            "cancelled_ids": {"type": "array", "items": {"type": "string"}},
            "notes": {"type": "string", "description": "One or two sentences for the parish staff about anything unclear."},
        },
        "required": ["events", "cancelled_ids", "notes"],
    },
}

SYSTEM = """You keep the events list current for the Our Lady of Guadalupe Catholic Church (Helotes, Texas) touch-screen kiosk and events website. Each week you read the new parish bulletin and submit the events in it.

WHAT TO INCLUDE (events people attend)
- Include only things people come to at a set date and time or on a regular schedule: special Masses and holy days, reconciliation services, novenas, devotions and prayer nights, retreats, classes and Bible studies, information meetings, socials, dinners, festivals and bazaars, concerts, youth and family events, contests and games. A registration or sign-up belongs to the event it is for (put the link in qr), not as its own item.
- Ongoing devotions (e.g. Thursday Adoration) only when this bulletin promotes them with a flyer or an announcement box.
- Leave out everything that is not an event to attend, even if it has a box or flyer: job openings and hiring, thank-you notes and recaps of past events, second collections, donation drives, fundraisers and item sales (umbrellas, raffles, auctions), capital campaigns and debt reports, volunteer recruiting, ministry directories and contact lists, registration or envelope reminders, FORMED or app sign-ups, warnings (such as fake emails), and general announcements.
- Also leave out: the regular weekend/daily Mass and confession schedule, the pastor's letter, readings, Mass intentions, prayer and sick lists, staff and office information, the weekly calendar grid, and sponsor advertisements (usually on the last pages). Leave out anything that has already ended as of today's date.

NEW EVENTS
- Go through every page and include every upcoming event people attend that is not already on the kiosk. If you are not sure something is an event people attend, leave it out.

EXISTING EVENTS
- You are given the events already on the kiosk. When the bulletin mentions one of them, return it with the same id and existing=true, with the details updated from the bulletin.
- Do not return existing events the bulletin does not mention; they stay on the kiosk automatically until they end.
- Put an id in cancelled_ids only when the bulletin says the event is cancelled.

STYLE (match the existing entries)
- English title in title case, no ALL CAPS. Dates like "Saturday, December 5, 2026", "December 5–6, 2026", "By December 15, 2026", "Thursdays". Times like "6 p.m.", "8–10 a.m.", "9:30 a.m.–noon"; "" if no time. Use an en dash (–) for ranges and curly apostrophes (’).
- Description: 1–3 warm, plain sentences inviting the reader, with the practical details (cost, who is invited, how to sign up). No emojis. Use "\\n\\n" between paragraphs if a schedule really needs it.
- Location: the specific room or building if given, otherwise "Our Lady of Guadalupe, Helotes".
- Spanish: natural parish Spanish using "usted". Dates like "Sábado 5 de diciembre de 2026", "Del 3 al 11 de diciembre de 2026", "5 y 6 de diciembre de 2026", "Jueves". Times like "6 p. m.", "8–10 a. m.", "mediodía". If the bulletin prints the event in Spanish, use its wording.

TIMING
- startsAt: when it begins, Central time, "YYYY-MM-DDTHH:MM" (use T00:00 if there is no time).
- endsAt: the moment it should disappear from the kiosk. Use the end time of the last session. If only a start time is given, add the usual length (Mass 1 hour, most events 2 hours). If only a date, use 23:59 that day. A deadline ("by December 15") ends at 23:59 that day. A registration for a later event ends when that event ends.
- Recurring with no end date ("Thursdays", "First Saturday of each month"): recurring=true, endsAt=null. Otherwise recurring=false.

IMAGES (photos only, never flyers)
- The kiosk shows a photograph for each event, never a crop of the bulletin's text. Do not give a box that contains words, headings, dates, a QR code, or a designed flyer.
- If the bulletin shows a photograph that belongs to this event (a real picture of people, a place or an object next to or inside its text box), give that photograph in flyer: its red box label (candidate) if a red box is exactly the photo, otherwise a box [x0, y0, x1, y1] on a 0–1000 scale of the page around the photo alone. Use only photos that clearly go with this event, not general parish photos or ads.
- If the only picture has words printed over it, or the event is only text, set flyer=null and text_only=true. The bot makes a clean title card instead.
- flyer_es: a separate photo for the Spanish version only if the bulletin has one; otherwise null.
- For an existing event, give a photo only if this bulletin has one for it; otherwise flyer=null to keep the current picture.

LINKS
- qr.url must be copied exactly from a decoded QR code (Q#) or a link listed for the page, or from the existing event. Never type, guess or shorten a URL. If a flyer's QR code was not decoded, use qr=null.
- qr.label: a short action such as "Register for the Women’s ACTS Retreat"; qr.label_es: the same in Spanish (never leave it empty).
- Fill in every Spanish field (title_es, date_es, time_es, location_es, description_es); never leave one empty."""


REVIEW_TOOL = {
    "name": "review_crops",
    "description": "Report whether each crop is correct.",
    "input_schema": {
        "type": "object",
        "properties": {"crops": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "ok": {"type": "boolean"},
                "photo": {"type": "boolean", "description": "false if the right picture for this event has words, a QR code or a flyer in it (no clean photo), so a title card should be used instead"},
                "box": {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                        "description": "Corrected [x0, y0, x1, y1] on a 0-1000 scale of the page, when ok is false."},
            },
            "required": ["key", "ok"]}}},
        "required": ["crops"],
    },
}


def ai_providers():
    found = []
    if os.environ.get("CLOUDFLARE_API_TOKEN") and os.environ.get("CLOUDFLARE_ACCOUNT_ID"):
        found.append(("Cloudflare", call_cloudflare))
    if os.environ.get("GEMINI_API_KEY") and not GEMINI_DOWN[0]:
        found.append(("Gemini", call_gemini))
    if os.environ.get("OPENROUTER_API_KEY"):
        found.append(("OpenRouter", call_openrouter))
    if os.environ.get("ANTHROPIC_API_KEY"):
        found.append(("Claude", call_claude))
    return found


WHOLE_BULLETIN_AIS = ("Gemini", "Claude")  # strong enough to read a whole bulletin at once


def call_ai(content, tool, max_tokens=16000, whole=False):
    """Send text and pictures to the AI and get back JSON shaped like tool["input_schema"].
    Tries each AI service that has a key, in order, until one answers. whole=True uses only the
    services that can read a whole bulletin in one request."""
    providers = ai_providers()
    if whole:
        providers = [p for p in providers if p[0] in WHOLE_BULLETIN_AIS]
        if not providers:
            raise BotError("No AI that can read a whole bulletin is available.")
    if not providers:
        raise KeyProblem("No AI key is set up. See automation/HOW-IT-WORKS.md (Accounts and costs).")
    problems = []
    for name, call in providers:
        try:
            return call(content, tool, max_tokens)
        except KeyProblem as exc:
            problems.append(f"{name}: {exc}")
            if len(providers) == 1:
                raise
        except BotError as exc:
            problems.append(f"{name}: {exc}")
            if "free daily limit" in str(exc) and len(providers) == 1:
                raise
    raise BotError("No AI service could read this:\n- " + "\n- ".join(p.splitlines()[0] for p in problems))


def call_claude(content, tool, max_tokens):
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip(), max_retries=4, timeout=900)
    resp = client.messages.create(
        model=AI_MODEL or "claude-sonnet-5-5", max_tokens=max_tokens, system=SYSTEM, tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason == "max_tokens":
        raise BotError("The AI's answer was cut off (too long). Re-run the workflow.")
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    raise BotError("The AI did not return any events.")


def parse_json_reply(text, tool):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start > 0:
        text = text[start:]
    result = json.loads(text)
    if isinstance(result, list) and tool["name"] == "submit_events":
        result = {"events": result, "cancelled_ids": [], "notes": ""}
    if not isinstance(result, dict):
        raise json.JSONDecodeError("not an object", text, 0)
    return result


# Free OpenRouter models that can read pictures, best first. The bot tries the next one when a model
# fails, refuses, or gives an unreadable answer. Override with the AI_MODEL variable (comma-separated).
OPENROUTER_FREE_MODELS = [
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
    "google/gemma-4-26b-a4b-it:free",
    "particle-ai/particle-1:free",
    "openrouter/free",
]


# Cloudflare Workers AI models that can read pictures. The free plan gives 10,000 "neurons" a day;
# one bulletin read page by page uses roughly 3,000-5,000.
CLOUDFLARE_MODELS = [
    "@cf/meta/llama-4-scout-17b-16e-instruct",
]


def call_cloudflare(content, tool, max_tokens):
    account = os.environ["CLOUDFLARE_ACCOUNT_ID"].strip()
    return call_openai_style(
        content, tool, min(max_tokens, 8000),
        url=f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['CLOUDFLARE_API_TOKEN'].strip()}",
                 "Content-Type": "application/json"},
        models=[m.strip() for m in (os.environ.get("CLOUDFLARE_MODEL") or "").split(",") if m.strip()]
        or CLOUDFLARE_MODELS,
        service="Cloudflare", key_help="Create a new Workers AI API token in the Cloudflare dashboard "
        "(AI → Workers AI → Use REST API) and replace the CLOUDFLARE_API_TOKEN secret on GitHub.")


def call_openrouter(content, tool, max_tokens):
    return call_openai_style(
        content, tool, max(max_tokens, 16000),
        url="https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY'].strip()}",
                 "Content-Type": "application/json",
                 "HTTP-Referer": "https://commsolg.github.io/olg-kiosk/", "X-Title": "OLG Kiosk Bulletin Bot"},
        models=[m.strip() for m in AI_MODEL.split(",") if m.strip()] or OPENROUTER_FREE_MODELS,
        service="OpenRouter", key_help="Create a new one at https://openrouter.ai/settings/keys and replace "
        "the OPENROUTER_API_KEY secret on GitHub.")


def call_openai_style(content, tool, max_tokens, url, headers, models, service, key_help):
    parts = []
    for block in content:
        if block["type"] == "text":
            parts.append({"type": "text", "text": block["text"]})
        else:
            src = block["source"]
            parts.append({"type": "image_url", "image_url": {"url": f"data:{src['media_type']};base64,{src['data']}"}})
    parts.append({"type": "text", "text": "Reply with only a JSON object (no other text) that follows this JSON schema:\n"
                                          + json.dumps(tool["input_schema"])})
    problems = []
    global AI_REQUESTS
    for model in models:
        if MODEL_STRIKES.get(model, 0) >= 2:
            continue
        if not time_left():
            problems.append("out of time for this run")
            break
        body = {"model": model, "temperature": 0.2, "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": parts}]}
        if model in NO_JSON_MODE:
            body.pop("response_format")
        problem = f"{model}: no answer"
        for attempt in range(3):
            if service == "OpenRouter" and AI_REQUESTS >= AI_REQUEST_BUDGET:
                raise BotError(f"Stopped after {AI_REQUESTS} AI requests to stay under the free daily limit. "
                               "The bot will finish tomorrow.")
            AI_REQUESTS += 1
            try:
                resp = requests.post(url, headers=headers, json=body, timeout=150)
            except requests.RequestException as exc:
                problem = f"{model}: no answer in time ({type(exc).__name__})"
                break
            if resp.status_code in (401, 403):
                raise KeyProblem(f"{service} refused the key. {key_help}")
            if resp.status_code == 400 and "response_format" in body:  # some models refuse JSON mode
                body.pop("response_format")
                NO_JSON_MODE.add(model)
                continue
            if resp.status_code == 429:  # busy: don't wait around, try the next model
                problem = f"{model}: busy"
                break
            if resp.status_code != 200:
                problem = f"{model}: error {resp.status_code} {resp.text[:160]}"
                break
            data = resp.json()
            if data.get("error"):
                problem = f"{model}: {str(data['error'])[:160]}"
                break
            choice = (data.get("choices") or [{}])[0]
            try:
                result = parse_json_reply((choice.get("message") or {}).get("content"), tool)
                MODEL_STRIKES[model] = 0
                log(f"  Answer from {data.get('model', model)}")
                return result
            except json.JSONDecodeError:
                problem = f"{model}: unreadable answer"
        MODEL_STRIKES[model] = MODEL_STRIKES.get(model, 0) + 1
        problems.append(problem)
        log(f"  {problem}. Trying the next model…")
    if not problems:
        problems.append("every model was busy or failing earlier in this run")
    raise BotError(f"None of the {service} models could read the bulletin this time:\n- " + "\n- ".join(problems)
                   + "\nNothing was changed; the bot will try again tomorrow.")


GEMINI_MODELS = ["gemini-flash-latest", "gemini-flash-lite-latest"]
GEMINI_DOWN = [False]  # set when Gemini fails, so the rest of the run uses the backup AI


def _gemini_message(resp):
    try:
        return str(resp.json().get("error", {}).get("message") or resp.text)[:400]
    except ValueError:
        return resp.text[:400]
GEMINI_LAST_CALL = [0.0]


def call_gemini(content, tool, max_tokens):
    models = [m.strip() for m in AI_MODEL.split(",") if m.strip() and m.strip().startswith("gemini")] or GEMINI_MODELS
    problem = None
    for model in models:
        try:
            return _call_gemini_model(model, content, tool, max_tokens)
        except BotError as exc:
            problem = exc
            if "does not offer the model" not in str(exc):
                raise
    raise problem


def _call_gemini_model(model, content, tool, max_tokens):
    import time
    wait = 13 - (time.monotonic() - GEMINI_LAST_CALL[0])  # free tier: about 5 requests a minute
    if wait > 0:
        time.sleep(wait)
    parts = []
    for block in content:
        if block["type"] == "text":
            parts.append({"text": block["text"]})
        else:
            parts.append({"inline_data": {"mime_type": block["source"]["media_type"], "data": block["source"]["data"]}})
    parts.append({"text": "Reply with only a JSON object (no other text) that follows this JSON schema:\n"
                          + json.dumps(tool["input_schema"])})
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2,
                             "maxOutputTokens": max(max_tokens * 2, 32768)},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(), "Content-Type": "application/json"}
    resp = None
    for attempt in range(3):
        if not time_left():
            raise BotError("Ran out of time waiting for Gemini; the bot will try again tomorrow.")
        GEMINI_LAST_CALL[0] = time.monotonic()
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=240)
        except requests.RequestException as exc:
            raise BotError(f"Gemini did not answer in time ({type(exc).__name__}).")
        if resp.status_code == 429 and re.search(r"quota|RESOURCE_EXHAUSTED|limit", resp.text, re.I):
            GEMINI_DOWN[0] = True
            raise BotError("Gemini says this key is over its free limit right now: "
                           + _gemini_message(resp) + " (A brand-new key can take a few hours to get its "
                           "free quota. The bot will try again tomorrow.)")
        if resp.status_code in (429, 500, 503, 504):  # busy: short wait, then try again
            time.sleep(20)
            continue
        break
    if resp.status_code == 404:
        raise BotError(f"Gemini does not offer the model '{model}' any more. On GitHub, go to Settings → Secrets and "
                       "variables → Actions → Variables and set AI_MODEL to a current Flash model name "
                       "(see https://ai.google.dev/gemini-api/docs/models).")
    if resp.status_code in (400, 401, 403) and "API key" in resp.text:
        raise KeyProblem("Gemini refused the API key. Create a new one at https://aistudio.google.com/apikey "
                       "and replace the GEMINI_API_KEY secret on GitHub.")
    if resp.status_code != 200:
        GEMINI_DOWN[0] = True
        raise BotError(f"Gemini returned an error ({resp.status_code}): {_gemini_message(resp)}")
    data = resp.json()
    cand = (data.get("candidates") or [{}])[0]
    if cand.get("finishReason") == "MAX_TOKENS":
        raise BotError("The AI's answer was cut off (too long). Re-run the workflow.")
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
    try:
        return parse_json_reply(text, tool)
    except json.JSONDecodeError:
        raise BotError(f"The AI's answer was not readable. It began: {text[:300]!r}")


def page_header(page):
    lines = [f"PAGE {page['n']}"]
    if page["cands"]:
        lines.append("Red boxes: " + "; ".join(f"C{k} {norm(b, page)}" for k, b in enumerate(page["cands"], 1)))
    if page["qrs"]:
        lines.append("Decoded QR codes (blue): " + "; ".join(
            f"Q{k} {norm(q['box'], page)} -> {q['url']}" for k, q in enumerate(page["qrs"], 1)))
    if page["links"]:
        lines.append("Links in the PDF: " + "; ".join(page["links"]))
    return "\n".join(lines)


def page_by_page():
    flag = (os.environ.get("PAGE_BY_PAGE") or "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no"):
        return False
    # Free models handle one page at a time far better than a whole bulletin.
    first = (ai_providers() or [("", None)])[0][0]
    return first in ("Cloudflare", "OpenRouter")


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 3}


def same_event(a, b):
    if slug(a.get("id") or "") == slug(b.get("id") or ""):
        return True
    if (a.get("startsAt") or "")[:10] != (b.get("startsAt") or "")[:10]:
        return False
    wa, wb = _words(a.get("title")), _words(b.get("title"))
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.5


def combine(results):
    """Join the answers for single pages into one answer, merging events that appear on several pages."""
    out = {"events": [], "cancelled_ids": [], "notes": ""}
    notes = []
    for r in results:
        out["cancelled_ids"] += [c for c in r.get("cancelled_ids") or [] if c not in out["cancelled_ids"]]
        if r.get("notes"):
            notes.append(r["notes"])
        for ev in r.get("events") or []:
            if not isinstance(ev, dict):
                continue
            match = next((m for m in out["events"] if same_event(m, ev)), None)
            if not match:
                out["events"].append(dict(ev))
                continue
            for k, v in ev.items():  # fill in whatever the first page left out
                if v not in (None, "", [], {}) and match.get(k) in (None, "", [], {}):
                    match[k] = v
            if match.get("existing") or ev.get("existing"):
                match["existing"] = True
    out["notes"] = " ".join(notes)[:600]
    return out


def read_bulletin_by_page(pages, en, es, bulletin_date, today):
    import time
    global AI_DEADLINE
    if AI_DEADLINE is None:
        AI_DEADLINE = time.monotonic() + AI_MINUTES * 60
    brief = [{"id": e["id"], "title": e.get("title"), "date": e.get("date")} for e in en]
    results, failed = [], []
    for page in pages:
        if not time_left():
            failed += [p["n"] for p in pages if p["n"] >= page["n"]]
            log("  Out of time for this run; the rest of the pages will be read tomorrow.")
            break
        content = [
            {"type": "text", "text":
             f"Today is {today:%A, %B %-d, %Y}. This is page {page['n']} of {len(pages)} of the bulletin for "
             f"{bulletin_date:%A, %B %-d, %Y}.\n\nEvents already on the kiosk (id, title, date):\n"
             + json.dumps(brief, ensure_ascii=False) + hidden_note()},
            {"type": "text", "text": page_header(page)},
            image_block(page_picture(page)),
            {"type": "text", "text":
             f"Submit only the events shown on THIS page (page {page['n']}); use {page['n']} as flyer.page. "
             "If this page has no events (for example only ads, readings or the Mass schedule), "
             "submit an empty events list."},
        ]
        try:
            results.append(call_ai(content, EVENTS_TOOL, max_tokens=8000))
            log(f"  Page {page['n']}: {len(results[-1].get('events') or [])} events")
        except KeyProblem:
            raise
        except BotError as exc:
            failed.append(page["n"])
            log(f"  Page {page['n']} could not be read: {str(exc).splitlines()[0]}")
            if "free daily limit" in str(exc):
                failed += [p["n"] for p in pages if p["n"] > page["n"]]
                break
        time.sleep(3)  # stay well under the free per-minute limit
    if len(failed) == len(pages):
        raise BotError("No page of the bulletin could be read. The free AI models may be busy; "
                       "the bot will try again tomorrow.")
    result = combine(results)
    result["failed_pages"] = failed
    return result


def read_bulletin(pages, en, es, bulletin_date, today):
    import time
    global AI_DEADLINE
    if AI_DEADLINE is None:
        AI_DEADLINE = time.monotonic() + AI_MINUTES * 60
    if page_by_page():
        return read_bulletin_by_page(pages, en, es, bulletin_date, today)
    try:
        return read_whole_bulletin(pages, en, es, bulletin_date, today)
    except KeyProblem:
        raise
    except BotError as exc:
        if ai_providers() and time_left():
            log(f"  {exc}\n  Trying the backup AI one page at a time…")
            result = read_bulletin_by_page(pages, en, es, bulletin_date, today)
            result["notes"] = (f"Gemini could not read the bulletin ({str(exc)[:300]}); the backup AI was used. "
                               + (result.get("notes") or ""))
            return result
        raise


def read_whole_bulletin(pages, en, es, bulletin_date, today):
    existing = [dict(e, es=es.get(e["id"], {})) for e in en]
    content = [{"type": "text", "text":
                f"Today is {today:%A, %B %-d, %Y}. This is the bulletin for {bulletin_date:%A, %B %-d, %Y}.\n\n"
                "Events already on the kiosk:\n" + json.dumps(existing, ensure_ascii=False, indent=1)
                + hidden_note()}]
    for page in pages:
        content.append({"type": "text", "text": page_header(page)})
        content.append(image_block(page_picture(page)))
    content.append({"type": "text", "text": "Submit this bulletin's events."})
    return call_ai(content, EVENTS_TOOL, whole=True)


# ---------------------------------------------------------------- flyers

def flyer_box(flyer, pages):
    """Return (page, box in PDF points) or None."""
    if not flyer or not flyer.get("page"):
        return None
    n = int(flyer["page"])
    if not 1 <= n <= len(pages):
        return None
    page = pages[n - 1]
    cand = (flyer.get("candidate") or "").strip().upper()
    if cand.startswith("C") and cand[1:].isdigit() and 1 <= int(cand[1:]) <= len(page["cands"]):
        return page, page["cands"][int(cand[1:]) - 1], False
    box = flyer.get("box")
    if box and len(box) == 4:
        return page, from_norm(box, page), True
    return None


def from_norm(box, page, pad=0.012):
    x0, y0, x1, y1 = [max(0.0, min(1000.0, float(v))) / 1000 for v in box]
    x0, x1 = sorted((x0, x1))
    y0, y1 = sorted((y0, y1))
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(1, x1 + pad), min(1, y1 + pad)
    return x0 * page["w"], y0 * page["h"], x1 * page["w"], y1 * page["h"]


def crop(page, box):
    img = page["render"]
    sx, sy = img.width / page["w"], img.height / page["h"]
    x0, y0, x1, y1 = box
    return img.crop((int(x0 * sx), int(y0 * sy), int(x1 * sx), int(y1 * sy)))


def review_crops(jobs, pages):
    """Ask the AI to check each crop once and fix boxes that cut off or include too much."""
    if not jobs or not time_left():
        return
    content = [{"type": "text", "text":
                "Check each cropped picture. A crop is ok when it shows only a photograph that belongs to the "
                "named event, with no text, headings, dates, QR codes or parts of a flyer. If the photo is there "
                "but the crop includes text or cuts it off, set ok=false and give a corrected box around the "
                "photo alone on the 0–1000 scale of its page. If there is no clean photo for the event (the "
                "picture is a designed flyer or has words printed over it), set photo=false."}]
    used = sorted({j["page"]["n"] for j in jobs})
    for n in used:
        content.append({"type": "text", "text": page_header(pages[n - 1])})
        content.append(image_block(page_picture(pages[n - 1])))
    for j in jobs:
        content.append({"type": "text", "text":
                        f"Crop {j['key']}: '{j['title']}' from page {j['page']['n']}, box {norm(j['box'], j['page'])}"})
        img = crop(j["page"], j["box"])
        img.thumbnail((1000, 1000))
        content.append(image_block(jpeg_b64(img)))
    try:
        result = call_ai(content, REVIEW_TOOL, max_tokens=4000)
    except Exception as exc:  # the first pass already worked; keep its crops
        log(f"Crop review skipped: {exc}")
        return
    by_key = {j["key"]: j for j in jobs}
    for item in result.get("crops", []):
        j = by_key.get(item.get("key"))
        if j and item.get("photo") is False:
            j["drop"] = True
            log(f"  No clean photo for {j['title']}; using a title card")
            continue
        if j and not item.get("ok") and item.get("box") and len(item["box"]) == 4:
            j["box"] = from_norm(item["box"], j["page"])
            log(f"  Adjusted crop for {j['title']}")


CARD_FONTS = [ROOT / "events" / "texgyretermes-regular.otf",
              Path("/usr/share/texmf/fonts/opentype/public/tex-gyre/texgyretermes-regular.otf"),
              Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")]


def _card_font(size):
    from PIL import ImageFont
    for f in CARD_FONTS:
        if f.exists():
            return ImageFont.truetype(str(f), size)
    return ImageFont.load_default(size)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for word in text.split():
        test = (line + " " + word).strip()
        if draw.textlength(test, font=font) <= width or not line:
            line = test
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def title_card(title, date, time_text, name, spanish=False):
    """A simple parish-branded picture for events that have only text in the bulletin."""
    W, H, pad = 1200, 900, 90
    green, gold, cream = (35, 74, 59), (201, 164, 92), (240, 235, 222)
    img = Image.new("RGB", (W, H), green)
    d = ImageDraw.Draw(img)
    d.rectangle((28, 28, W - 29, H - 29), outline=gold, width=3)
    head = "NUESTRA SEÑORA DE GUADALUPE · HELOTES" if spanish else "OUR LADY OF GUADALUPE · HELOTES"
    hf = _card_font(30)
    d.text(((W - d.textlength(head, font=hf)) / 2, 92), head, font=hf, fill=gold)
    size = 96
    while True:  # largest title size that fits in four lines
        tf = _card_font(size)
        lines = _wrap(d, title, tf, W - 2 * pad)
        if len(lines) <= 4 or size <= 48:
            break
        size -= 6
    lines = lines[:4]
    lh = int(size * 1.15)
    sub = [t for t in (date, time_text) if t]
    sf = _card_font(44)
    block = len(lines) * lh + 60 + len(sub) * 58
    y = max(170, (H - block) / 2 + 30)
    for line in lines:
        d.text(((W - d.textlength(line, font=tf)) / 2, y), line, font=tf, fill="white")
        y += lh
    y += int(size * 0.35) + 10
    d.line(((W / 2 - 70, y), (W / 2 + 70, y)), fill=gold, width=3)
    y += 38
    for t in sub:
        t = t if len(t) <= 70 else t[:67].rstrip() + "…"
        size_t, f = 44, sf
        while d.textlength(t, font=f) > W - 2 * pad and size_t > 28:  # long schedules: smaller type, never off the card
            size_t -= 2
            f = _card_font(size_t)
        d.text(((W - d.textlength(t, font=f)) / 2, y), t, font=f, fill=cream)
        y += 58
    return save_webp(img, name)


PHOTO_DIR = ROOT / "photos"
PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
try:  # iPhone photos (.HEIC)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    PHOTO_TYPES -= {".heic", ".heif"}


def _squash(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _photo_score(stem, e):
    """How much of the photo's file name is made of words from the event's title or id (0 to 1)."""
    name = _squash(stem)
    if not name:
        return 0
    if name == _squash(e.get("id")):
        return 1
    words = {w for w in re.findall(r"[a-z0-9]+", f"{e.get('title', '')} {e.get('id', '')}".lower()) if len(w) >= 4}
    covered = sum(len(w) for w in words if w in name)
    return min(1, covered / len(name))


def apply_staff_photos(en, report):
    if not PHOTO_DIR.is_dir():
        return
    photos = [f for f in sorted(PHOTO_DIR.iterdir()) if f.suffix.lower() in PHOTO_TYPES]
    chosen = {}  # event id -> (score, photo); each photo goes to the event it fits best
    for f in photos:
        scored = sorted(((_photo_score(f.stem, e), e["id"]) for e in en), reverse=True)
        if scored and scored[0][0] >= 0.5:
            score, eid = scored[0]
            if eid not in chosen or score > chosen[eid][0]:
                chosen[eid] = (score, f)
        else:
            report.append(f"- 📷 Photo {f.name} doesn't match any event on the kiosk right now. "
                          "Rename it with words from the event's title, or it will be used once that event appears.")
    for e in en:
        if e["id"] not in chosen:
            continue
        f = chosen[e["id"]][1]
        name = f"photo-{slug(f.stem)}.webp"
        target = ROOT / name
        if not target.exists() or target.stat().st_mtime < f.stat().st_mtime:
            from PIL import ImageOps
            with Image.open(f) as im:
                save_webp(ImageOps.exif_transpose(im), name)
        if e.get("image") != name:
            e["image"] = name
            report.append(f"- 📷 Using your photo {f.name} for {e.get('title')}")


def save_webp(img, name):
    img = img.convert("RGB")
    img.thumbnail((1600, 1600))
    img.save(ROOT / name, "WEBP", quality=82, method=6)
    return name


# ---------------------------------------------------------------- merging

def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:60] or "event"


def merge(result, pages, en, es, bulletin_date, now, known_urls, review=True):
    by_id = {e["id"]: e for e in en}
    stamp = f"{bulletin_date:%Y%m%d}"
    changes = {"added": [], "updated": [], "cancelled": [], "warnings": []}

    for cid in result.get("cancelled_ids", []):
        if cid in by_id:
            changes["cancelled"].append(by_id.pop(cid)["title"])
            es.pop(cid, None)

    jobs, staged = [], []
    staged_text_only = {}
    for ev in result.get("events", []):
        if is_hidden(ev):
            continue
        eid = slug(ev.get("id") or ev.get("title"))
        old = by_id.get(eid)
        e = dict(old) if old else {"id": eid}
        for k in ("title", "date", "time", "location", "description"):
            e[k] = (ev.get(k) or "").strip()
        e["startsAt"] = iso_local(ev.get("startsAt"))
        e["endsAt"] = iso_local(ev.get("endsAt"))
        e["recurring"] = bool(ev.get("recurring"))
        e["lastSeen"] = bulletin_date.isoformat()
        if not e["endsAt"] and not e["recurring"]:
            changes["warnings"].append(f"{e['title']}: no end time was given, so it was skipped.")
            continue
        ends = parse_when(e["endsAt"])
        if ends and ends <= now:
            continue

        qr = ev.get("qr")
        old_qr = (old or {}).get("flyerQr") or {}
        if qr and qr.get("url") and not old_qr.get("responderLink"):  # a hand-picked public signup link wins
            url = qr["url"].strip()
            if re.search(r"docs\.google\.com/forms/.*/edit", url):
                changes["warnings"].append(f"{e['title']}: the flyer's QR code opens a Google Form's edit page, "
                                           "which the public cannot use. Add the public form link by hand.")
            elif url in known_urls:
                same = old_qr.get("url") == url
                label = (qr.get("label") or "").strip() or (old_qr.get("label") if same else "") or "Open the flyer link"
                label_es = ((qr.get("label_es") or "").strip() or (old_qr.get("labelEs") if same else "")
                            or "Abra el enlace del volante")
                e["flyerQr"] = {"url": url, "label": label, "labelEs": label_es}
            else:
                changes["warnings"].append(f"{e['title']}: ignored a link that was not printed in the bulletin ({url}).")

        s = dict(es.get(eid, {}))
        for k in ("title", "date", "time", "location", "description"):
            s[k] = (ev.get(k + "_es") or "").strip() or s.get(k, "")

        for which in ("flyer", "flyer_es"):
            found = flyer_box(ev.get(which), pages)
            if found:
                page, box, drawn = found
                key = f"{eid}{'-es' if which == 'flyer_es' else ''}"
                jobs.append({"key": key, "title": e["title"], "page": page, "box": box, "which": which,
                             "drawn": drawn})
        staged.append((e, s, old))
        staged_text_only[eid] = bool(ev.get("text_only")) and not ev.get("flyer") and not ev.get("flyer_es")
        by_id[eid] = e
        es[eid] = s

    if review:  # every crop gets a second look: it must be a clean photo, not text from the bulletin
        for n in sorted({j["page"]["n"] for j in jobs}):
            review_crops([j for j in jobs if j["page"]["n"] == n], pages)
    for j in jobs:
        if j.get("drop"):
            staged_text_only[j["key"].removesuffix("-es")] = True
    job_by_key = {j["key"]: j for j in jobs if not j.get("drop")}
    for e, s, old in staged:
        eid = e["id"]
        en_job, es_job = job_by_key.get(eid), job_by_key.get(eid + "-es")
        if en_job:
            e["image"] = save_webp(crop(en_job["page"], en_job["box"]), f"event-{stamp}-{eid}.webp")
        if es_job:
            es_name = save_webp(crop(es_job["page"], es_job["box"]), f"event-{stamp}-{eid}-es.webp")
            if not e.get("image"):
                e["image"] = es_name
            else:
                s["image"] = es_name
                e["gallery"] = [{"image": es_name, "caption": "Flyer in Spanish", "captionEs": "Volante en español"}]
                s["gallery"] = [{"image": e["image"], "caption": "Flyer in English", "captionEs": "Volante en inglés"}]
        if not en_job and not es_job and (staged_text_only.get(eid) or not e.get("image")
                                          or not str(e.get("image", "")).startswith(("photo-", "event-"))):
            e["image"] = title_card(e["title"], e.get("date"), e.get("time"), f"event-{stamp}-{eid}.webp")
            if s.get("title"):
                s["image"] = title_card(s["title"], s.get("date"), s.get("time"),
                                        f"event-{stamp}-{eid}-es.webp", spanish=True)
            e.pop("gallery", None)
            s.pop("gallery", None)
        changes["updated" if old else "added"].append(e["title"])

    return list(by_id.values()), es, changes


def collect_urls(obj, out):
    if isinstance(obj, dict):
        for v in obj.values():
            collect_urls(v, out)
    elif isinstance(obj, list):
        for v in obj:
            collect_urls(v, out)
    elif isinstance(obj, str) and obj.startswith("http"):
        out.add(obj.strip())
    return out


FALLBACK_IMAGE = "events/olg-masthead.png"


def validate(en, es):
    problems = []
    for e in en:
        name = e.get("title") or e.get("id")
        if not e.get("image") or not (ROOT / e["image"]).exists():
            log(f"  {name}: no picture, using the parish masthead")
            e["image"] = FALLBACK_IMAGE
        for k in ("id", "title", "date", "location", "description", "image"):
            if not e.get(k):
                problems.append(f"{name}: missing {k}")
        if e.get("image") and not (ROOT / e["image"]).exists():
            problems.append(f"{name}: picture file {e['image']} is missing")
        if e.get("endsAt") and not parse_when(e["endsAt"]):
            problems.append(f"{name}: endsAt '{e['endsAt']}' is not a valid time")
        if e.get("flyerQr") and e["flyerQr"].get("url") and not e["flyerQr"].get("labelEs"):
            e["flyerQr"]["labelEs"] = "Abra el enlace del volante"
        s = es.get(e.get("id"), {})
        if not s.get("title"):
            problems.append(f"{name}: missing Spanish version")
    if len({e.get('id') for e in en}) != len(en):
        problems.append("two events share the same id")
    if problems:
        raise BotError("The update was not published because of these problems:\n- " + "\n- ".join(problems))


# ------------------------------------------------------------------- main

REPORT_FILE = ROOT / "automation" / "last-run.md"


def summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    text = "\n".join(lines) + "\n"
    log(text)
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)
    stamp = dt.datetime.now(TZ).strftime("%A, %B %-d, %Y at %-I:%M %p")
    REPORT_FILE.write_text(f"# Last bot run: {stamp} (Central)\n\n{text}", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="read the current bulletin even if it was already done")
    ap.add_argument("--pdf", help="use this PDF file instead of downloading (testing)")
    ap.add_argument("--bulletin-date", help="YYYY-MM-DD, with --pdf")
    ap.add_argument("--fake-response", help="JSON file to use instead of asking the AI (testing)")
    ap.add_argument("--now", help="pretend it is this time, YYYY-MM-DDTHH:MM (testing)")
    args = ap.parse_args()

    now = parse_when(args.now) if args.now else dt.datetime.now(TZ)
    en, es = read_events()
    en, es, expired = prune(en, es, now)
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    commit_msg = "Remove past events" if expired else "Daily bulletin check: nothing new"
    report = []
    if expired:
        report.append("**Removed (already over):** " + ", ".join(expired))

    if args.pdf:
        pdf = Path(args.pdf).read_bytes()
        url = "local file"
        bdate = dt.date.fromisoformat(args.bulletin_date) if args.bulletin_date else now.date()
    else:
        url, bdate = find_bulletin(now.date())
        pdf = download_pdf(url)
    digest = hashlib.sha256(pdf).hexdigest()

    if digest == state.get("lastBulletin", {}).get("sha256") and not args.force:
        log(f"The bulletin for {bdate} was already read. Nothing new.")
    else:
        log(f"Reading the bulletin for {bdate} ({len(pdf) // 1024} KB)…")
        pages = analyze_pdf(pdf)
        log(f"  {len(pages)} pages, {sum(len(p['qrs']) for p in pages)} QR codes found")
        if args.fake_response:
            result = json.loads(Path(args.fake_response).read_text())
        else:
            result = read_bulletin(pages, en, es, bdate, now)
        if not result.get("events"):
            raise BotError(f"No events were found in the bulletin for {bdate}. "
                           "It may not have downloaded correctly. Nothing was changed.")
        known = collect_urls(en, set())
        for p in pages:
            known.update(q["url"] for q in p["qrs"])
            known.update(p["links"])
        en, es, ch = merge(result, pages, en, es, bdate, now, known, review=not args.fake_response)
        en, es, _ = prune(en, es, now)
        failed = result.get("failed_pages") or []
        if failed:
            report.append(f"- ⚠️ Could not read page(s) {', '.join(map(str, failed))} (the free AI models were "
                          "busy or refused). The bot will read this bulletin again tomorrow to catch anything missed.")
        else:
            state["lastBulletin"] = {"date": bdate.isoformat(), "sha256": digest, "url": url,
                                     "readAt": now.isoformat(timespec="seconds")}
        commit_msg = f"Update parish events from the {bdate:%B %-d} bulletin"
        report.insert(0, f"### Bulletin for {bdate:%B %-d, %Y}")
        for label, key in (("Added", "added"), ("Updated", "updated"), ("Cancelled", "cancelled")):
            if ch[key]:
                report.append(f"**{label}:** " + ", ".join(ch[key]))
        for w in ch["warnings"]:
            report.append(f"- ⚠️ {w}")
        if result.get("notes"):
            report.append(f"_Note from the bot: {result['notes']}_")

    apply_staff_photos(en, report)
    en = sort_events(en)
    validate(en, es)
    write_events(en, es)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n")
    report.append(f"Events now on the kiosk: {len(en)}")
    summary(report)
    msg_file = os.environ.get("COMMIT_MSG_FILE")
    if msg_file:
        Path(msg_file).write_text(commit_msg + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except BotError as exc:
        summary(["### ❌ The kiosk was not updated", str(exc),
                 "The kiosk keeps showing the current events, and past events still disappear on their own."])
        sys.exit(1)
    except Exception as exc:  # unexpected problem: record it so a helper can see it without the GitHub log
        import traceback
        summary(["### ❌ The kiosk was not updated (unexpected error)", f"{type(exc).__name__}: {exc}",
                 "```", "".join(traceback.format_exc()[-3000:]), "```",
                 "The kiosk keeps showing the current events, and past events still disappear on their own."])
        sys.exit(1)

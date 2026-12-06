"""Auto captions: write a caption for a clip in the style its account already uses.

The writer (Claude Haiku) is shown what the account's owner wrote before, some of it next to the
thumbnail it went with, and then the new thumbnail. For a reel, trial reel or post it writes the
caption; for a story it writes the text on the link sticker. @mentions are left out on purpose:
who is in a clip is not something the writer is asked to judge.

The Anthropic API key is read from the environment or from a file in the home folder, never from
the database or the repo."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import threading
from collections import Counter
from pathlib import Path

from sqlalchemy.orm import Session

from . import settings as settings_mod
from .blocks import kind_of
from .models import Account, CaptionFeedback, Job, MediaItem
from .paths import resolve

log = logging.getLogger("farm.captions")

MODEL = "claude-haiku-5-5"
PRICE_IN, PRICE_OUT = 0.10, 0.50  # dollars per million tokens (prompts under 100K tokens)
KEY_FILE = Path.home() / ".phonefarm-anthropic-key"
PICTURED = 8      # past captions shown together with their thumbnail
LISTED = 80       # further past captions given as text only
AVOID = 6         # the account's latest captions, which the new one must not repeat
FRAMES = 3        # frames from the clip shown next to the thumbnail when the caption is about what happens
STYLES = ("own", "playful")  # own = the way he has always captioned; playful = one longer, light-hearted sentence about the clip
_TAG = re.compile(r"(?<![\w@])@[\w.]+")

_SCHEMA = {
    "type": "object",
    "properties": {
        "people": {"type": "integer", "description": "How many people are clearly visible in the new picture."},
        "caption": {"type": "string"},
    },
    "required": ["people", "caption"],
    "additionalProperties": False,
}


class CaptionError(Exception):
    """Why a caption couldn't be written, in words for the person at the Mac. `soft` = this one
    clip couldn't be done (the writer declined it, a bad answer, the service was unreachable), so
    a generic line from the account's own history can stand in; otherwise it is a setup problem."""

    def __init__(self, message: str, soft: bool = False):
        super().__init__(message)
        self.soft = soft


def api_key() -> str:
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        return key
    try:
        return KEY_FILE.read_text().strip()
    except OSError:
        return ""


def strip_tags(text: str) -> str:
    """The caption without its @mentions (those are added from the people list, not written)."""
    return re.sub(r"\s{2,}", " ", _TAG.sub("", text or "")).strip()


def guide_key(kind: str, account_id: int, style: str = "own") -> str:
    """Settings key of the owner's own notes for the writer: stories share one note (the same
    story goes to every account), and so does the playful voice; reels in his own style have
    one per account."""
    if kind == "story":
        return "caption_guide:story"
    return "caption_guide:playful" if style == "playful" else f"caption_guide:reel:{account_id}"


def account_style(account_id: int) -> str:
    """How this account's reels and trial reels are captioned: "own" (the way it always has been)
    unless the owner chose "playful" for it."""
    v = settings_mod.get(f"caption_style:{account_id}", "own")
    return v if v in STYLES else "own"


def set_account_style(account_id: int, style: str) -> None:
    settings_mod.set_many({f"caption_style:{account_id}": style})


def _text_of(job: Job, kind: str) -> str:
    return (job.link_text if kind == "story" else strip_tags(job.caption)).strip()


def history(s: Session, account: Account, kind: str, without_media: int | None = None, style: str = "own") -> list[dict]:
    """What the owner wrote on this account for this kind of post, newest first:
    [{"text", "media_id", "media_kind", "thumb"}]. Verdicts from the test page come first.
    `without_media` leaves one clip out (testing against a clip he already captioned).
    For the playful style only the test page's verdicts count: his past captions are the other style."""
    out: list[dict] = []
    seen: set[tuple[int | None, str]] = set()

    def add(text: str, media: MediaItem | None) -> None:
        text = text.strip()
        key = (media.id if media is not None else None, text.lower())
        if not text or key in seen or (media is not None and media.id == without_media):
            return
        seen.add(key)
        out.append({"text": text, "media_id": media.id if media is not None else None,
                    "media_kind": media.kind if media is not None else "",
                    "thumb": resolve(media.thumb_path) if media is not None else None})

    for f in (s.query(CaptionFeedback).filter(CaptionFeedback.account_id == account.id, CaptionFeedback.kind == kind,
                                              CaptionFeedback.style == style)
              .order_by(CaptionFeedback.id.desc()).limit(40)):
        text = f.suggested if f.verdict == "good" else f.correction
        add(text if kind == "story" else strip_tags(text), s.get(MediaItem, f.media_id) if f.media_id else None)
    if style == "playful":
        return out
    for j in s.query(Job).filter(Job.account_id == account.id).order_by(Job.run_date.desc(), Job.id.desc()).limit(600):
        # lines the app wrote are not examples of how he writes (they would feed on themselves)
        if (kind_of(j.action) == "story") == (kind == "story") and not j.auto_caption:
            add(_text_of(j, kind), j.media)
    return out


def recent_lines(s: Session, account: Account, kind: str, but: int | None = None) -> list[str]:
    """The account's latest lines of this kind, whoever wrote them, for "don't repeat these"."""
    out: list[str] = []
    for j in s.query(Job).filter(Job.account_id == account.id, Job.id != (but or -1)).order_by(Job.run_date.desc(), Job.id.desc()).limit(80):
        if (kind_of(j.action) == "story") == (kind == "story"):
            t = _text_of(j, kind)
            if t and t not in out:
                out.append(t)
                if len(out) >= AVOID:
                    break
    return out


def _image(src: Path | bytes) -> dict:
    data = src if isinstance(src, bytes) else src.read_bytes()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.standard_b64encode(data).decode()}}


def frames(media: MediaItem, n: int = FRAMES) -> list[bytes]:
    """A few JPEG frames spread through a video, taken from its small hover copy on the Mac, so
    the writer can tell what happens and not only how the clip opens. [] for a photo, a clip
    with no hover copy yet, or when ffmpeg can't read it."""
    clip = resolve(media.hover_path) if media.kind == "video" else None
    if clip is None:
        return []
    length = min(media.duration_s or 0.0, 20.0)
    out: list[bytes] = []
    for i in range(n):
        at = length * (i + 1) / (n + 1) if length > 1 else 0.0
        try:
            r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at:.2f}", "-i", str(clip), "-frames:v", "1",
                                "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "5", "-"], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return out
        if r.returncode == 0 and r.stdout:
            out.append(r.stdout)
        if length <= 1:
            break
    return out


def _system(account: Account, kind: str, guide: str, style: str = "own") -> str:
    platform = account.platform.value.capitalize() if hasattr(account.platform, "value") else str(account.platform)
    if kind != "story" and style == "playful":
        text = (
            f"You write the caption for a short video that is about to be posted on the {platform} account "
            f"@{account.handle}. The account's owner wants one short, light-hearted sentence in his own voice: "
            "first person, casual, a little cheeky, the way someone captions his own clip for his friends. Aim for "
            "roughly five to ten words.\n\n"
            "The line has to belong to this video. Work out what is going on from the pictures (where he is, what "
            "he is doing, what happens, how he reacts) and build the joke or the remark on that, so it would not "
            "fit under a different clip. Say only what the pictures can back up: no plans, times, announcements or "
            "promises (going live, new videos, links), and no words put in someone's mouth, because he posts these "
            "without checking them and a made-up fact would be his to answer for. When the pictures don't show "
            "much, a plain reaction line is the right answer. Keep it playful and clean, the kind of line that is "
            "fine on any feed: joke about the situation, not about bodies or touching. Leave out @mentions of "
            "other accounts (the app adds those), hashtags and emoji.\n\n"
            "You get the video's thumbnail and then a few frames from it in order. Also report how many people "
            "are clearly visible."
        )
        if guide.strip():
            text += f"\n\nThe owner describes the voice he wants like this, and it outranks the above:\n{guide.strip()}"
        return text
    if kind == "story":
        what = (f"You write the short text on the link sticker of a story that is about to go up on the {platform} "
                f"account @{account.handle}. The sticker is what viewers tap, so the text tells them what the link "
                "gives them. The account's owner chooses that text by what the story shows: mainly whether it is a "
                "photo or a video, and whether he is alone in it or with someone else.")
        tail = ("Some of his past lines were tied to a holiday or a sale. Those were one-offs, so don't reuse them "
                "unless the picture itself calls for it.")
    else:
        what = (f"You write the caption for a short video that is about to be posted on the {platform} account "
                f"@{account.handle}. The account's owner writes his own captions in a consistent personal style, "
                "and yours has to read as if he typed it himself.")
        tail = ("Leave out @mentions of other accounts: the app adds those itself. Don't add hashtags or emoji "
                "unless his own captions use them.")
    text = (
        f"{what}\n\n"
        "You will see what he wrote before on this account, newest first, some of it next to the picture it went "
        "with. Work out the pattern from those: how long they are, capitals and punctuation, the slang he uses, "
        "and how closely the words follow what the picture shows. Then look at the new picture and write the one "
        "line he would most likely have written for it. Staying inside his habits matters more than being clever "
        "or descriptive, and length is the strongest habit of all: if nearly everything he wrote is one or two "
        f"words, so is yours. When you are told which lines he used most recently, choose a different short one "
        f"from his range rather than repeating one of those or writing a longer line. {tail}\n\n"
        "Also report how many people are clearly visible in the new picture."
    )
    if guide.strip():
        text += f"\n\nThe owner describes his own habit like this, and it outranks what you infer:\n{guide.strip()}"
    return text


def _blocks(examples: list[dict], kind: str, media: MediaItem, thumb: Path, avoid: list[str],
            style: str = "own", extra: list[bytes] | None = None) -> list[dict]:
    """The examples (a stable prefix, cached between calls for the same account), then the new picture."""
    blocks: list[dict] = []
    pictured, used_texts = [], set()
    for e in examples:  # prefer pictures whose captions differ from one another
        if e["thumb"] is not None and e["text"].lower() not in used_texts and len(pictured) < PICTURED:
            pictured.append(e)
            used_texts.add(e["text"].lower())
    for e in pictured:
        blocks.append(_image(e["thumb"]))
        blocks.append({"type": "text", "text": f'For this {e["media_kind"] or "clip"} he wrote: "{e["text"]}"'})
    rest = [e for e in examples if e not in pictured][:LISTED]
    if kind == "story":
        counts = Counter((e["text"], e["media_kind"] or "?") for e in rest)
        lines = [f'- "{t}" on a {k}' + (f" ({n} times)" if n > 1 else "") for (t, k), n in counts.most_common()]
    else:
        lines = [f'- "{e["text"]}"' for e in rest]
    if style == "playful":
        listing = ("Those are lines he approved for this account." if pictured else "No lines have been approved for this account yet.")
        if lines:
            listing += " More that he approved:\n" + "\n".join(lines)
    else:
        listing = "More of what he wrote on this account, newest first:\n" + "\n".join(lines) if lines else "That is everything he has written so far."
    blocks.append({"type": "text", "text": listing, "cache_control": {"type": "ephemeral"}})
    blocks.append(_image(thumb))
    for f in extra or []:
        blocks.append(_image(f))
    ask = f"This is the new {media.kind}" + (f": its thumbnail, then {len(extra)} frames from it in order" if extra else "") + ". Write his line for it."
    if avoid:
        ask += " His latest lines on this account were " + ", ".join(f'"{a}"' for a in avoid) + (
            ". A story line may repeat when the picture is the same kind." if kind == "story"
            else ". Don't reuse their wording or their joke, so the account doesn't repeat itself." if style == "playful"
            else ". Yours must not be any of those: pick a different one of his usual kind of line, no longer than his usually are.")
    blocks.append({"type": "text", "text": ask})
    return blocks


def suggest(s: Session, account: Account, kind: str, media: MediaItem, avoid: list[str] | None = None,
            leave_out_own: bool = False, style: str = "own") -> dict:
    """One caption for `media` on `account`: {"caption", "people", "examples", "tokens_in",
    "tokens_out", "cost"}. Raises CaptionError with a plain reason when it can't be written."""
    key = api_key()
    if not key:
        raise CaptionError(f"No Anthropic API key on this Mac yet (expected in {KEY_FILE}).")
    thumb = resolve(media.thumb_path)
    if thumb is None:
        raise CaptionError("This clip has no thumbnail on the Mac yet.")
    if kind == "story" or style not in STYLES:
        style = "own"
    examples = history(s, account, kind, without_media=media.id if leave_out_own else None, style=style)
    if avoid is None:
        avoid = [e["text"] for e in examples[:AVOID]]
    guide = settings_mod.get(guide_key(kind, account.id, style), "")
    extra = frames(media) if style == "playful" else []
    if style == "own" and not examples and not guide.strip():
        raise CaptionError(f"@{account.handle} has no past {'story texts' if kind == 'story' else 'captions'} to learn from. Add a note for the writer first.")

    import anthropic  # late: the rest of the app must start even where the package is missing

    client = anthropic.Anthropic(api_key=key, timeout=60.0)
    system = _system(account, kind, guide, style)
    messages: list[dict] = [{"role": "user", "content": _blocks(examples, kind, media, thumb, avoid, style, extra)}]
    usage = {"tokens_in": 0, "tokens_out": 0, "cost": 0.0, "examples": len(examples), "frames": len(extra)}
    taken = {a.strip().lower() for a in avoid}
    caption, people = "", 0
    for attempt in (1, 2):
        try:
            resp = client.messages.create(
                model=MODEL,
                max_tokens=4000,
                system=system,
                messages=messages,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}},
            )
        except anthropic.AuthenticationError:
            raise CaptionError("The Anthropic API key on this Mac was refused. Check it in the Anthropic console.")
        except anthropic.RateLimitError:
            raise CaptionError("Anthropic is rate-limiting this key right now. Try again in a minute.", soft=True)
        except anthropic.APIStatusError as e:
            raise CaptionError(f"Anthropic answered with an error ({e.status_code}): {e.message}"[:300], soft=True)
        except anthropic.APIConnectionError:
            raise CaptionError("Couldn't reach Anthropic. Check the internet connection.", soft=True)

        u = resp.usage
        fresh, written, read = u.input_tokens or 0, u.cache_creation_input_tokens or 0, u.cache_read_input_tokens or 0
        usage["tokens_in"] += fresh + written + read
        usage["tokens_out"] += u.output_tokens or 0
        usage["cost"] += ((fresh + written * 1.25 + read * 0.1) * PRICE_IN + (u.output_tokens or 0) * PRICE_OUT) / 1_000_000
        if resp.stop_reason == "refusal":
            raise CaptionError("The writer declined this picture.", soft=True)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except ValueError:
            raise CaptionError("The writer's answer was cut off.", soft=True)
        caption = str(data.get("caption") or "").strip().strip('"').strip()
        people = int(data.get("people") or 0)
        if kind != "story":
            caption = strip_tags(caption)
        if not caption:
            raise CaptionError("The writer came back with an empty caption.", soft=True)
        if kind == "story" or caption.lower() not in taken:
            break
        # it repeated one of the account's latest lines: say so once, then fall back to his own range
        if attempt == 1:
            messages = messages + [{"role": "assistant", "content": resp.content},
                                   {"role": "user", "content": f'"{caption}" is one of his latest lines, so it would repeat. Give a different line of the same kind.'}]
        else:
            caption = generic(examples, kind, media, avoid) or caption
    return {"caption": caption, "people": people, **usage}


def generic(examples: list[dict], kind: str, media: MediaItem, avoid: list[str]) -> str:
    """A safe stand-in from the account's own history: the line he has used most (so the least
    tied to one clip), for a story the one he uses most on that kind of media, skipping his
    latest lines where there is a choice."""
    pool = [e for e in examples if kind != "story" or e["media_kind"] in ("", media.kind)] or examples
    counts = Counter(e["text"] for e in pool)
    ranked = sorted(counts, key=lambda t: (-counts[t], len(t)))
    skip = {a.lower() for a in avoid}
    return next((t for t in ranked if t.lower() not in skip), ranked[0] if ranked else "")


def suggest_or_generic(s: Session, account: Account, kind: str, media: MediaItem, avoid: list[str] | None = None,
                       leave_out_own: bool = False, style: str = "own") -> dict:
    """`suggest`, but when this one clip can't be written a generic line stands in, flagged:
    {"caption", "generic": True, "why"}. Setup problems (no key, nothing to learn from) still raise."""
    try:
        return {**suggest(s, account, kind, media, avoid=avoid, leave_out_own=leave_out_own, style=style), "generic": False, "why": ""}
    except CaptionError as e:
        if not e.soft:
            raise
        examples = history(s, account, kind, without_media=media.id if leave_out_own else None)
        line = generic(examples, kind, media, avoid if avoid is not None else [x["text"] for x in examples[:AVOID]])
        if not line:
            raise
        log.warning("caption for media %s on @%s: %s; using a generic line", media.id, account.handle, e)
        return {"caption": line, "people": 0, "generic": True, "why": str(e), "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "examples": len(examples), "frames": 0}


# ---- the switch: captions written by themselves for posts saved empty ----

AUTO_ACTIONS = ("ig_reel", "ig_trial", "ig_story")
_auto_lock = threading.Lock()
_auto_running = False


def enabled() -> bool:
    return settings_mod.as_bool(settings_mod.get("auto_captions", "false"))


def _empty(job: Job) -> bool:
    if kind_of(job.action) == "story":
        return bool((job.link or "").strip()) and not (job.link_text or "").strip()
    return not (job.caption or "").strip()


def after_save(job: Job, before: tuple[str, str] | None) -> None:
    """Called when a post is saved. Empty text with the switch on: mark it to be written.
    Text the owner changed: it is his now. Unchanged text keeps whatever it was."""
    action = job.action.value if hasattr(job.action, "value") else str(job.action)
    if _empty(job):
        job.auto_caption = "pending" if enabled() and action in AUTO_ACTIONS and (job.media_id or job.origin_media_id) else ""
        job.auto_note = ""
    elif before is None or before != (job.caption, job.link_text):
        job.auto_caption, job.auto_note = "", ""


def write_for(s: Session, job: Job) -> bool:
    """Write the waiting caption of one post (and of the copies of the same story). False when it
    can't be done right now for a reason that is not about this clip (no key, nothing to learn from)."""
    from . import faces
    from .models import JobLog, JobStatus

    account = job.account
    kind = "story" if kind_of(job.action) == "story" else "reel"
    group = []
    if kind == "story" and job.group_key:
        group = s.query(Job).filter(Job.group_key == job.group_key, Job.id != job.id).all()
        done = next((g for g in group if g.auto_caption in ("done", "generic") and g.link_text), None)
        if done is not None:  # the same story already has its line on another account
            job.link_text, job.auto_caption, job.auto_note = done.link_text, done.auto_caption, done.auto_note
            return True
    media = job.media or (s.get(MediaItem, job.origin_media_id) if job.origin_media_id else None)
    if media is None:
        return False
    try:
        r = suggest_or_generic(s, account, kind, media, avoid=recent_lines(s, account, kind, but=job.id),
                               style=account_style(account.id) if kind == "reel" else "own")
    except CaptionError as e:
        job.auto_note = str(e)[:200]
        return False
    note = f"Stock line: {r['why']}" if r["generic"] else ""
    if kind == "story":
        job.link_text = r["caption"]
        for g in group:
            if g.auto_caption == "pending" and g.status in (JobStatus.scheduled, JobStatus.failed):
                g.link_text, g.auto_caption, g.auto_note = r["caption"], "generic" if r["generic"] else "done", note
    else:
        who = faces.tags_for(s, account, media)
        job.caption = " ".join([r["caption"]] + [f"@{t}" for t in who["tags"]])
        if who["new"]:
            note = (note + " · " if note else "") + f"{len(who['new'])} new {'face' if len(who['new']) == 1 else 'faces'} in this clip"
    job.auto_caption, job.auto_note = "generic" if r["generic"] else "done", note
    s.add(JobLog(job_id=job.id, level="info", message=f"Caption written automatically: {job.link_text if kind == 'story' else job.caption}" + (f" ({note})" if note else "")))
    return True


def write_waiting() -> None:
    """Write every waiting caption, one at a time (each is told what the account used last)."""
    from .db import session_scope
    from .models import JobStatus

    global _auto_running
    with _auto_lock:
        if _auto_running:
            return
        _auto_running = True
    try:
        while True:
            with session_scope() as s:
                job = (s.query(Job).filter(Job.auto_caption == "pending", Job.auto_note == "", Job.status.in_([JobStatus.scheduled, JobStatus.failed]))
                       .order_by(Job.run_date, Job.sort_order, Job.id).first())
                if job is None:
                    return
                if not _empty(job):
                    job.auto_caption = ""
                elif not write_for(s, job):
                    job.auto_note = job.auto_note or "couldn't be written yet"
                    s.commit()
                    return  # a setup problem: the rest would fail the same way; they are retried at the next save or run
    except Exception:
        log.exception("auto captions")
    finally:
        with _auto_lock:
            _auto_running = False


def kick() -> None:
    threading.Thread(target=write_waiting, name="auto-captions", daemon=True).start()


def write_now(job_id: int) -> str:
    """Last chance, right before a post runs: write its caption if it is still waiting.
    Returns a line for the job log ("" when there was nothing to do)."""
    from .db import session_scope

    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None or job.auto_caption != "pending" or not _empty(job):
            return ""
        job.auto_note = ""
        if write_for(s, job):
            return ""  # write_for logged the caption itself
        return f"No caption could be written ({job.auto_note}); posting without one"


def retag(s: Session) -> None:
    """After the owner says who someone is: bring the @tags of app-written reel captions that
    haven't posted yet in line with it."""
    from . import faces
    from .models import JobStatus

    for job in s.query(Job).filter(Job.auto_caption.in_(["done", "generic"]), Job.status.in_([JobStatus.scheduled, JobStatus.failed])):
        if kind_of(job.action) == "story" or job.media is None:
            continue
        who = faces.tags_for(s, job.account, job.media)
        job.caption = " ".join([strip_tags(job.caption)] + [f"@{t}" for t in who["tags"]])
        parts = [p for p in job.auto_note.split(" · ") if p and "new face" not in p]
        if who["new"]:
            parts.append(f"{len(who['new'])} new {'face' if len(who['new']) == 1 else 'faces'} in this clip")
        job.auto_note = " · ".join(parts)

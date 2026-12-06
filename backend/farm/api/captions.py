"""Caption test page: pick clips for an account, have a caption written for each (nothing is
saved to a post), and record which ones were right."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .. import captions, faces
from .. import settings as settings_mod
from ..blocks import kind_of
from ..db import get_session
from ..models import Account, CaptionFeedback, Job, JobStatus, MediaItem
from ..paths import resolve

router = APIRouter(prefix="/captions", tags=["captions"])


def _account(s: Session, account_id: int) -> Account:
    a = s.get(Account, account_id)
    if a is None:
        raise HTTPException(404, "account not found")
    return a


def _kind(kind: str) -> str:
    if kind not in ("reel", "story"):
        raise HTTPException(400, "kind must be reel or story")
    return kind


def _style(style: str) -> str:
    if style not in captions.STYLES:
        raise HTTPException(400, "style must be own or playful")
    return style


@router.get("/status")
def status(account_id: int | None = None, kind: str = "reel", style: str = "own", s: Session = Depends(get_session)):
    out = {"ready": bool(captions.api_key()), "model": captions.MODEL, "key_file": str(captions.KEY_FILE), "guide": "", "examples": 0, "account_style": "own"}
    if account_id is not None:
        a = _account(s, account_id)
        out["guide"] = settings_mod.get(captions.guide_key(_kind(kind), a.id, _style(style)), "")
        out["examples"] = len(captions.history(s, a, kind, style=style))
        out["account_style"] = captions.account_style(a.id)
    return out


class GuideIn(BaseModel):
    account_id: int
    kind: str
    text: str
    style: str = "own"


@router.put("/guide")
def put_guide(body: GuideIn, s: Session = Depends(get_session)):
    a = _account(s, body.account_id)
    settings_mod.set_many({captions.guide_key(_kind(body.kind), a.id, _style(body.style)): body.text.strip()})
    return {"guide": body.text.strip()}


class StyleIn(BaseModel):
    account_id: int
    style: str


@router.put("/style")
def put_style(body: StyleIn, s: Session = Depends(get_session)):
    """Which way of writing this account's reels and trial reels get from now on."""
    a = _account(s, body.account_id)
    captions.set_account_style(a.id, _style(body.style))
    return {"account_style": body.style}


@router.get("/candidates")
def candidates(account_id: int, kind: str = "reel", source: str = "new", count: int = 10, s: Session = Depends(get_session)):
    """Clips to try the writer on. `new`: album clips this account hasn't used for this kind,
    newest first. `past`: clips he already captioned here, with what he wrote, to compare."""
    a = _account(s, account_id)
    _kind(kind)
    count = max(1, min(count, 30))
    mine = [j for j in s.query(Job).filter(Job.account_id == a.id, Job.media_id.isnot(None)).order_by(Job.run_date.desc(), Job.id.desc())
            if (kind_of(j.action) == "story") == (kind == "story")]
    out: list[dict] = []
    if source == "past":
        seen: set[int] = set()
        for j in mine:
            text = (j.link_text if kind == "story" else j.caption).strip()
            if not text or j.media_id in seen or j.media is None or resolve(j.media.thumb_path) is None:
                continue
            seen.add(j.media_id)
            out.append({"media_id": j.media_id, "filename": j.media.filename, "media_kind": j.media.kind, "actual": text, "date": j.run_date.isoformat()})
            if len(out) >= count:
                break
        return out
    used = {j.media_id for j in mine if j.status != JobStatus.cancelled}
    albums = a.device.albums_for(a.platform) if a.device is not None else []
    q = s.query(MediaItem).filter(MediaItem.device_id == a.device_id, MediaItem.present.is_(True), MediaItem.thumb_path != "")
    q = q.filter(or_(*[MediaItem.albums.contains(n) for n in albums]) if albums else MediaItem.id < 0)
    if kind == "reel":
        q = q.filter(MediaItem.kind == "video")
    for m in q.order_by(func.coalesce(MediaItem.added_at, MediaItem.created_at).desc(), MediaItem.id.desc()).limit(400):
        if m.id in used or resolve(m.thumb_path) is None:
            continue
        out.append({"media_id": m.id, "filename": m.filename, "media_kind": m.kind, "actual": "", "date": ""})
        if len(out) >= count:
            break
    return out


class SuggestIn(BaseModel):
    account_id: int
    kind: str
    media_id: int
    avoid: list[str] | None = None  # lines already used in this run, so a batch doesn't repeat itself
    past: bool = False              # the clip already has his caption: leave that out of the examples
    style: str = "own"


@router.post("/suggest")
def suggest(body: SuggestIn, s: Session = Depends(get_session)):
    a = _account(s, body.account_id)
    m = s.get(MediaItem, body.media_id)
    if m is None:
        raise HTTPException(404, "clip not found")
    avoid = None
    if body.avoid is not None:
        latest = [e["text"] for e in captions.history(s, a, _kind(body.kind), without_media=m.id if body.past else None, style=_style(body.style))[:captions.AVOID]]
        avoid = list(dict.fromkeys(body.avoid[-captions.AVOID:] + latest))
    try:
        out = captions.suggest_or_generic(s, a, _kind(body.kind), m, avoid=avoid, leave_out_own=body.past, style=_style(body.style))
    except captions.CaptionError as e:
        raise HTTPException(409, str(e))
    # who is in the clip is the face matcher's job, not the writer's: reels only, and only on accounts that tag
    who = faces.tags_for(s, a, m) if body.kind == "reel" else {"tags": [], "new": []}
    s.commit()
    out["tags"], out["new_people"] = who["tags"], len(who["new"])
    return out


class FeedbackIn(BaseModel):
    account_id: int
    kind: str
    media_id: int
    suggested: str
    verdict: str            # good | bad
    correction: str = ""
    style: str = "own"


@router.post("/feedback")
def feedback(body: FeedbackIn, s: Session = Depends(get_session)):
    a = _account(s, body.account_id)
    if body.verdict not in ("good", "bad"):
        raise HTTPException(400, "verdict must be good or bad")
    # one verdict per clip per account and kind: a new one replaces the old
    s.query(CaptionFeedback).filter(CaptionFeedback.account_id == a.id, CaptionFeedback.kind == _kind(body.kind),
                                    CaptionFeedback.media_id == body.media_id, CaptionFeedback.style == _style(body.style)).delete()
    s.add(CaptionFeedback(account_id=a.id, kind=body.kind, style=body.style, media_id=body.media_id, suggested=body.suggested.strip(),
                          verdict=body.verdict, correction=body.correction.strip()))
    s.commit()
    return {"saved": True}

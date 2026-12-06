"""People page: the face groups found in the clips, and who the owner says each one is."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from datetime import date

from .. import captions, faces
from .. import settings as settings_mod
from ..db import get_session
from ..models import Account, Face, Person, Platform
from ..paths import resolve

router = APIRouter(prefix="/people", tags=["people"])

_ORDER = {"": 0, "owner": 1, "tagged": 2, "untagged": 3, "ignore": 4}


def _listing(s: Session) -> dict:
    me = faces.likely_owner(s)
    vouched = dict(s.query(Face.person_id, func.count(Face.id)).filter(Face.sure.is_(True)).group_by(Face.person_id).all())
    clips = dict(s.query(Face.person_id, func.count(func.distinct(Face.media_id))).group_by(Face.person_id).all())
    people = []
    for p in s.query(Person).all():
        shown = [f.id for f in s.query(Face).filter(Face.person_id == p.id).order_by(Face.size.desc()).limit(6)]
        people.append({"id": p.id, "role": p.role, "tag": p.tag, "clips": clips.get(p.id, 0), "faces": shown,
                       "suggestion": {"tag": p.tag, "clips": vouched.get(p.id, 0)} if not p.role and p.tag else None,
                       "probably_you": not p.role and p.id == me})
    people = [p for p in people if p["clips"]]
    people.sort(key=lambda p: (_ORDER.get(p["role"], 9), -p["clips"], p["id"]))
    accounts = [{"id": a.id, "handle": a.handle, "device": a.device.name if a.device is not None else "", "tags_on": faces.tags_on(s, a)}
                for a in s.query(Account).filter(Account.platform == Platform.instagram).order_by(Account.device_id, Account.sort_order)]
    with_s = faces.progress()
    with_s["waiting"] = len(faces._targets(s)) if not with_s["running"] else max(0, with_s["total"] - with_s["done"])
    return {"people": people, "scan": with_s, "accounts": accounts}


@router.get("")
def people(s: Session = Depends(get_session)):
    return _listing(s)


@router.post("/scan")
def scan(s: Session = Depends(get_session)):
    try:
        faces.start_scan()
    except faces.FaceError as e:
        raise HTTPException(409, str(e))
    return _listing(s)


class AnswerIn(BaseModel):
    role: str        # "" | owner | tagged | untagged | ignore
    tag: str = ""


@router.put("/{person_id}")
def answer(person_id: int, body: AnswerIn, s: Session = Depends(get_session)):
    p = s.get(Person, person_id)
    if p is None:
        raise HTTPException(404, "person not found")
    try:
        faces.answer(s, p, body.role, body.tag)
    except ValueError as e:
        raise HTTPException(400, str(e))
    captions.retag(s)
    s.commit()
    return _listing(s)


@router.get("/waiting")
def waiting(device_id: str, run_date: date, s: Session = Depends(get_session)):
    """New faces in the app-captioned reels planned on this phone that day: asked before the day runs."""
    out = faces.waiting_faces(s, device_id, run_date)
    s.commit()
    return out


@router.put("/face/{face_id}")
def answer_face(face_id: int, body: AnswerIn, s: Session = Depends(get_session)):
    f = s.get(Face, face_id)
    if f is None:
        raise HTTPException(404, "face not found")
    try:
        faces.answer_face(s, f, body.role, body.tag)
    except ValueError as e:
        raise HTTPException(400, str(e))
    captions.retag(s)
    s.commit()
    return {"saved": True}


class TagsIn(BaseModel):
    account_id: int
    on: bool


@router.put("/tags/account")
def account_tags(body: TagsIn, s: Session = Depends(get_session)):
    if s.get(Account, body.account_id) is None:
        raise HTTPException(404, "account not found")
    settings_mod.set_many({f"caption_tags:{body.account_id}": "true" if body.on else "false"})
    captions.retag(s)
    s.commit()
    return _listing(s)


@router.get("/face/{face_id}.jpg")
def face(face_id: int, s: Session = Depends(get_session)):
    f = s.get(Face, face_id)
    path = resolve(f.crop_path) if f is not None else None
    if path is None:
        raise HTTPException(404, "no picture")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

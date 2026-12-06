"""Who is in a clip: a face matcher that runs on this Mac.

Each video's thumbnail and a few frames are looked through for faces; the faces of one person in
one clip are averaged into a signature, and signatures are grouped into people. The owner then
says who each person is (himself, an @tag, no tag) on the People page; the matcher never names
anyone by itself. Signatures and crops stay in the data folder and are sent nowhere.

Detection and matching use OpenCV's YuNet and SFace models, fetched once from OpenCV's model
repository and checked against the checksums published there."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import urllib.request
from collections import Counter
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import settings as settings_mod
from .blocks import kind_of
from .config import DATA_DIR
from .db import session_scope
from .models import Account, Face, Job, MediaItem, Person
from .paths import resolve

log = logging.getLogger("farm.faces")

MODEL_DIR = DATA_DIR / "models"
FACE_DIR = DATA_DIR / "faces"
_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"
_MODELS = {
    "detect": ("face_detection_yunet/face_detection_yunet_2023mar.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "match": ("face_recognition_sface/face_recognition_sface_2021dec.onnx", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}
FRAMES = 4          # frames looked at per clip, besides the thumbnail
MIN_SCORE = 0.85    # detector confidence below this is not a face worth keeping
MIN_SIZE = 36       # narrower faces than this (pixels) give poor signatures
SAME_CLIP = 0.36    # two faces in one clip at least this alike are the same person
SAME_PERSON = 0.42  # a clip's person joins a known person at this likeness (SFace's own line is 0.36)
MERGE = 0.60        # two groups this alike after a scan are one person (never two who share a clip)
KNOWN = 0.50        # a face is filed under a named person only at this likeness to him...
MARGIN = 0.07       # ...and only when no other named person comes this close (two of the regulars look alike to the matcher)
_TAG = re.compile(r"(?<![\w@])@([\w.]+)")

_lock = threading.Lock()      # OpenCV's nets are not safe to share between threads
_nets: tuple | None = None
_scan = {"running": False, "done": 0, "total": 0, "error": "", "finished_at": None}


class FaceError(Exception):
    """Why faces couldn't be read, in words for the person at the Mac."""


def _model_file(which: str):
    rel, sha = _MODELS[which]
    path = MODEL_DIR / rel.rsplit("/", 1)[1]
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
        return path
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(_ZOO + rel, timeout=120) as r:
            data = r.read()
    except Exception as e:
        raise FaceError(f"Couldn't download the face model ({path.name}): {e}")
    if hashlib.sha256(data).hexdigest() != sha:
        raise FaceError(f"The downloaded face model ({path.name}) doesn't match its published checksum; not using it.")
    path.write_bytes(data)
    return path


def _load():
    global _nets
    if _nets is None:
        try:
            import cv2
        except ImportError:
            raise FaceError("The face matcher isn't installed on this Mac. It needs macOS 15 or newer; captions still work, only the @tags of people are left out.")
        det = cv2.FaceDetectorYN.create(str(_model_file("detect")), "", (320, 320), 0.8, 0.3, 50)
        rec = cv2.FaceRecognizerSF.create(str(_model_file("match")), "")
        _nets = (cv2, det, rec)
    return _nets


def _vec(blob: bytes):
    import numpy as np
    return np.frombuffer(blob, dtype=np.float32)


def _unit(v):
    import numpy as np
    n = float(np.linalg.norm(v))
    return (v / n).astype(np.float32) if n else v.astype(np.float32)


def _clip_people(media: MediaItem) -> list[dict]:
    """The distinct people seen in one clip: [{"embedding", "crop" (jpeg bytes), "seen", "size"}]."""
    import numpy as np
    from .captions import frames

    cv2, det, rec = _load()
    thumb = resolve(media.thumb_path)
    pictures = []
    if thumb is not None:
        img = cv2.imread(str(thumb))
        if img is not None:
            pictures.append(img)
    for b in frames(media, FRAMES):
        img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            pictures.append(img)
    groups: list[dict] = []
    for img in pictures:
        h, w = img.shape[:2]
        det.setInputSize((w, h))
        _n, found = det.detect(img)
        here = []
        for row in (found if found is not None else []):
            x, y, fw, fh, score = int(row[0]), int(row[1]), int(row[2]), int(row[3]), float(row[-1])
            if score >= MIN_SCORE and fw >= MIN_SIZE:
                here.append((x, y, fw, fh, _unit(rec.feature(rec.alignCrop(img, row)).flatten())))
        # two faces in one picture are two people, so each goes to a different group: best likeness first
        pairs = sorted(((float(g["mean"] @ f[4]), fi, gi) for fi, f in enumerate(here) for gi, g in enumerate(groups)), reverse=True)
        placed: dict[int, int] = {}
        for sim, fi, gi in pairs:
            if sim >= SAME_CLIP and fi not in placed and gi not in placed.values():
                placed[fi] = gi
        for fi, (x, y, fw, fh, e) in enumerate(here):
            if fi not in placed:
                groups.append({"sum": np.zeros(128, np.float32), "mean": e, "seen": 0, "size": 0, "crop": None})
                placed[fi] = len(groups) - 1
            g = groups[placed[fi]]
            g["sum"] += e
            g["mean"] = _unit(g["sum"])
            g["seen"] += 1
            if fw > g["size"]:
                pad = int(max(fw, fh) * 0.35)
                x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(w, x + fw + pad), min(h, y + fh + pad)
                crop = img[y0:y1, x0:x1]
                if crop.size:
                    side = 160 / max(crop.shape[:2])
                    crop = cv2.resize(crop, (max(1, int(crop.shape[1] * side)), max(1, int(crop.shape[0] * side))))
                    ok, jpg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
                    if ok:
                        g["size"], g["crop"] = fw, jpg.tobytes()
    # someone glimpsed in a single picture of several is usually a passer-by or a false hit
    need = 2 if len(pictures) >= 3 else 1
    return [{"embedding": g["mean"], "crop": g["crop"], "seen": g["seen"], "size": g["size"]} for g in groups if g["seen"] >= need and g["crop"]]


def _centroids(s: Session) -> dict[int, object]:
    import numpy as np
    sums: dict[int, object] = {}
    sure: dict[int, object] = {}
    for f in s.query(Face.person_id, Face.embedding, Face.sure):
        sums[f.person_id] = sums.get(f.person_id, np.zeros(128, np.float32)) + _vec(f.embedding)
        if f.sure:
            sure[f.person_id] = sure.get(f.person_id, np.zeros(128, np.float32)) + _vec(f.embedding)
    # what a person looks like is defined by the clips the owner vouched for, when there are any
    return {pid: _unit(sure.get(pid, v)) for pid, v in sums.items()}


def scan_media(s: Session, media: MediaItem, force: bool = False, centroids: dict | None = None) -> None:
    """Look through one clip and file the people in it. Does nothing for a clip already done
    (unless `force`), a photo, or a clip with no thumbnail on the Mac."""
    if media.kind != "video" or (media.faces_at is not None and not force) or resolve(media.thumb_path) is None:
        return
    with _lock:
        found = _clip_people(media)
        cents = centroids if centroids is not None else _centroids(s)
        for old in s.query(Face).filter(Face.media_id == media.id).all():
            s.delete(old)
        FACE_DIR.mkdir(parents=True, exist_ok=True)
        # the people of one clip are different people, so each known person is matched at most once
        pairs = sorted(((float(cents[pid] @ g["embedding"]), gi, pid) for gi, g in enumerate(found) for pid in cents), reverse=True)
        named = {p.id for p in s.query(Person).filter(Person.tag != "")}
        who: dict[int, int] = {}
        for sim, gi, pid in pairs:
            if sim < SAME_PERSON or gi in who or pid in who.values():
                continue
            if pid in named:
                rival = max((float(cents[q] @ found[gi]["embedding"]) for q in named if q != pid), default=0.0)
                if sim < KNOWN or sim - rival < MARGIN:
                    who[gi] = 0  # could be either of two named people: file as someone new and let him say
                    continue
            who[gi] = pid
        for gi, g in enumerate(found):
            person = s.get(Person, who[gi]) if who.get(gi) else None
            if person is None:
                person = Person()
                s.add(person)
                s.flush()
            face = Face(person_id=person.id, media_id=media.id, embedding=g["embedding"].tobytes(), seen=g["seen"], size=g["size"])
            s.add(face)
            s.flush()
            path = FACE_DIR / f"{face.id}.jpg"
            path.write_bytes(g["crop"])
            face.crop_path = str(path)
            # keep the running picture of who is who current for the rest of this pass
            mine = [_vec(f.embedding) for f in s.query(Face).filter(Face.person_id == person.id)]
            cents[person.id] = _unit(sum(mine))
        media.faces_at = datetime.now()
        s.flush()


def merge(s: Session, keep: Person, other: Person) -> None:
    """`other` turned out to be `keep`: move its clips over and drop it."""
    if keep.id == other.id:
        return
    s.query(Face).filter(Face.person_id == other.id).update({Face.person_id: keep.id})
    s.flush()
    s.expire(other)
    s.delete(other)
    s.flush()


def _consolidate(s: Session) -> None:
    """After a pass: groups that are plainly the same person become one (an answered one wins)."""
    while True:
        cents = _centroids(s)
        clips: dict[int, set[int]] = {}
        for pid, mid in s.query(Face.person_id, Face.media_id):
            clips.setdefault(pid, set()).add(mid)
        roles = {p.id: (p.role, p.tag) for p in s.query(Person)}
        ids = sorted(cents)
        pair = None
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                if float(cents[a] @ cents[b]) < MERGE or clips.get(a, set()) & clips.get(b, set()):
                    continue  # not alike enough, or seen together in a clip: two people
                if roles[a][1] or roles[b][1] or (roles[a][0] and roles[b][0] and roles[a] != roles[b]):
                    continue  # a named person only gains clips through `learn`, with its margin; or he told them apart himself
                pair = (a, b)
                break
            if pair:
                break
        if not pair:
            return
        pa, pb = s.get(Person, pair[0]), s.get(Person, pair[1])
        keep, other = (pa, pb) if pa.role or not pb.role else (pb, pa)
        merge(s, keep, other)


def _targets(s: Session) -> list[int]:
    """Clips worth looking through: videos whose thumbnail is already on the Mac (the working
    albums and what has been posted), not yet done. Nothing is pulled from a phone for this."""
    rows = s.query(MediaItem.id, MediaItem.thumb_path).filter(MediaItem.kind == "video", MediaItem.thumb_path != "", MediaItem.faces_at.is_(None)).all()
    return [mid for mid, thumb in rows if resolve(thumb) is not None]


def progress() -> dict:
    return dict(_scan)


def start_scan() -> dict:
    """Look through every waiting clip in the background."""
    if _scan["running"]:
        return progress()
    _load()  # fail here, with the reason, rather than inside the thread
    _scan.update(running=True, done=0, total=0, error="")

    def work():
        try:
            with session_scope() as s:
                ids = _targets(s)
            _scan["total"] = len(ids)
            for start in range(0, len(ids), 20):
                with session_scope() as s:
                    cents = _centroids(s)
                    for mid in ids[start:start + 20]:
                        m = s.get(MediaItem, mid)
                        if m is not None:
                            try:
                                scan_media(s, m, centroids=cents)
                            except Exception:
                                log.exception("faces: clip %s", mid)
                        _scan["done"] += 1
            with session_scope() as s:
                _consolidate(s)
                learn(s)
        except Exception as e:
            log.exception("face scan")
            _scan["error"] = str(e)[:200]
        finally:
            _scan.update(running=False, finished_at=datetime.now().isoformat())

    threading.Thread(target=work, name="face-scan", daemon=True).start()
    return progress()


# ---- tags ----

def aliases() -> dict[str, str]:
    """Misspelt handle -> the right one, for reading old captions."""
    try:
        return {str(k).lower(): str(v) for k, v in json.loads(settings_mod.get("caption_tag_aliases", "") or "{}").items()}
    except ValueError:
        return {}


def tags_in(text: str, fix: dict[str, str] | None = None) -> list[str]:
    fix = fix if fix is not None else aliases()
    return list(dict.fromkeys(fix.get(t.lower(), t) for t in _TAG.findall(text or "")))


def tags_on(s: Session, account: Account) -> bool:
    """Whether this account's reels get @tags added: his own switch, or by default what the
    account has done so far (an account that never tagged anyone stays that way)."""
    v = settings_mod.get(f"caption_tags:{account.id}", "")
    if v:
        return settings_mod.as_bool(v)
    return any("@" in (c or "") for (c,) in s.query(Job.caption).filter(Job.account_id == account.id, Job.caption.contains("@")).limit(1))


def people_in(s: Session, media: MediaItem) -> list[Person]:
    scan_media(s, media)
    ids = [pid for (pid,) in s.query(Face.person_id).filter(Face.media_id == media.id).order_by(Face.size.desc())]
    return [p for p in (s.get(Person, pid) for pid in dict.fromkeys(ids)) if p is not None]


def tags_for(s: Session, account: Account, media: MediaItem) -> dict:
    """{"tags": handles to add to this clip's caption on this account, "new": people in the clip
    he hasn't been asked about yet (ids)}. Empty when the account doesn't tag."""
    if not tags_on(s, account):
        return {"tags": [], "new": []}
    try:
        people = people_in(s, media)
    except FaceError as e:
        log.warning("faces: %s", e)
        return {"tags": [], "new": []}
    return {"tags": list(dict.fromkeys(p.tag for p in people if p.role == "tagged" and p.tag)),
            "new": [p.id for p in people if not p.role]}


def likely_owner(s: Session) -> int | None:
    """The person he has said is himself, else the one in more than half of all clips looked through."""
    me = s.query(Person).filter(Person.role == "owner").order_by(Person.id).first()
    if me is not None:
        return me.id
    counts = Counter(pid for pid, _mid in s.query(Face.person_id, Face.media_id).distinct())
    total = s.query(func.count(func.distinct(Face.media_id))).scalar() or 0
    if not counts:
        return None
    pid, n = counts.most_common(1)[0]
    return pid if n * 2 > total else None


def _named(s: Session, tag: str) -> Person:
    """The person carrying this handle (confirmed, else offered), made if there is none yet."""
    rows = s.query(Person).filter(func.lower(Person.tag) == tag.lower()).order_by(Person.id).all()
    p = next((r for r in rows if r.role == "tagged"), rows[0] if rows else None)
    if p is None:
        p = Person(tag=tag)
        s.add(p)
        s.flush()
    return p


def learn(s: Session) -> None:
    """Use what the owner already told us to sort faces the matcher can't tell apart by itself.

    1. A past reel caption of his naming exactly one handle says who the other person in that
       clip is: that face becomes a vouched-for example of the handle.
    2. Every other face not yet settled is filed under the named person it clearly resembles
       (KNOWN and MARGIN), never two faces of one clip under the same person.
    3. A caption naming several handles settles the last one by elimination, and the pass repeats.
    A handle found this way is only offered on the People page until he confirms it."""
    fix = aliases()
    captions: dict[int, list[str]] = {}
    for mid, caption, action in s.query(Job.media_id, Job.caption, Job.action).filter(Job.media_id.isnot(None), Job.caption.contains("@")):
        found = tags_in(caption, fix)
        if found and kind_of(action) != "story":
            captions[mid] = found
    me = likely_owner(s)
    settled = {p.id for p in s.query(Person).filter(Person.role.in_(["owner", "untagged", "ignore"]))} | ({me} if me else set())

    def vouch(face: Face, tag: str) -> None:
        face.person_id, face.sure = _named(s, tag).id, True

    def others(mid: int) -> list[Face]:
        return [f for f in s.query(Face).filter(Face.media_id == mid) if f.person_id not in settled]

    for mid, found in captions.items():
        rest = others(mid)
        if len(found) == 1 and len(rest) == 1:
            vouch(rest[0], found[0])
    s.flush()
    for _ in range(3):
        cents = _centroids(s)
        named = {p.id: p.tag.lower() for p in s.query(Person).filter(Person.tag != "")}
        taken: dict[int, set[int]] = {}
        for pid, mid in s.query(Face.person_id, Face.media_id).filter(Face.sure.is_(True)):
            taken.setdefault(mid, set()).add(pid)
        loose = [f for f in s.query(Face).filter(Face.sure.is_(False)) if f.person_id not in settled]
        scored = []
        for f in loose:
            e = _vec(f.embedding)
            sims = sorted(((float(cents[pid] @ e), pid) for pid in named if pid in cents), reverse=True)
            if sims and sims[0][0] >= KNOWN and (len(sims) == 1 or sims[0][0] - sims[1][0] >= MARGIN):
                scored.append((sims[0][0], f, sims[0][1]))
            elif f.person_id in named:
                scored.append((0.0, f, 0))  # was filed under a named person, no longer clearly him
        for sim, f, pid in sorted(scored, key=lambda x: -x[0]):
            if pid and pid not in taken.setdefault(f.media_id, set()):
                f.person_id = pid
                taken[f.media_id].add(pid)
            elif f.person_id in named and (not pid or f.person_id != pid):
                fresh = Person()
                s.add(fresh)
                s.flush()
                f.person_id = fresh.id
        s.flush()
        grew = False
        for mid, found in captions.items():  # elimination on captions naming several handles
            if len(found) < 2:
                continue
            rest = others(mid)
            have = {named.get(f.person_id) for f in rest}
            left_tags = [t for t in found if t.lower() not in have]
            left_faces = [f for f in rest if f.person_id not in named]
            if len(left_tags) == 1 and len(left_faces) == 1:
                vouch(left_faces[0], left_tags[0])
                grew = True
        s.flush()
        if not grew:
            break
    for p in s.query(Person).all():  # groups emptied by the sorting
        if not s.query(Face.id).filter(Face.person_id == p.id).first():
            s.delete(p)
    s.flush()


def answer(s: Session, person: Person, role: str, tag: str = "") -> Person:
    """The owner says who this is. The same answer given to two groups makes them one person."""
    tag = tag.strip().lstrip("@")
    if role not in ("", "owner", "tagged", "untagged", "ignore"):
        raise ValueError("unknown answer")
    if role == "tagged" and not re.fullmatch(r"[\w.]+", tag):
        raise ValueError("That doesn't look like a handle.")
    person.role, person.tag = role, tag if role == "tagged" else ""
    s.flush()
    if role in ("owner", "tagged"):
        twin = (s.query(Person).filter(Person.id != person.id, Person.role.in_([role, ""]) if role == "tagged" else Person.role == role,
                                       func.lower(Person.tag) == person.tag.lower()).order_by(Person.id).first())
        if twin is not None:  # the same answer for two groups (or for a group his captions already pointed to): one person
            twin.role = role
            merge(s, twin, person)
            person = twin
    learn(s)
    return person


def answer_face(s: Session, face: Face, role: str, tag: str = "") -> None:
    """The owner says who the person in this one clip is (the question asked before a day runs).
    Only this face moves, and it becomes a vouched-for example of whoever he named."""
    tag = tag.strip().lstrip("@")
    if role == "tagged":
        if not re.fullmatch(r"[\w.]+", tag):
            raise ValueError("That doesn't look like a handle.")
        target = _named(s, aliases().get(tag.lower(), tag))
        target.role = "tagged"
    elif role == "owner":
        target = s.query(Person).filter(Person.role == "owner").order_by(Person.id).first()
        if target is None:
            me = likely_owner(s)
            target = s.get(Person, me) if me else None
            if target is None:
                target = Person()
                s.add(target)
            target.role = "owner"
    elif role in ("untagged", "ignore"):
        alone = s.query(func.count(Face.id)).filter(Face.person_id == face.person_id).scalar() == 1
        target = s.get(Person, face.person_id) if alone else Person()
        if not alone:
            s.add(target)
        target.role, target.tag = role, ""
    else:
        raise ValueError("unknown answer")
    s.flush()
    face.person_id, face.sure = target.id, role in ("tagged", "owner")
    s.flush()
    learn(s)


def waiting_faces(s: Session, device_id: str, day) -> list[dict]:
    """People the owner hasn't been asked about, in the app-captioned reels this phone has planned
    for `day` on accounts that tag: one entry per person, with a face to show."""
    from .models import JobStatus
    out: list[dict] = []
    seen: set[int] = set()
    known = sorted({p.tag for p in s.query(Person).filter(Person.role == "tagged", Person.tag != "")}, key=str.lower)
    jobs = (s.query(Job).filter(Job.device_id == device_id, Job.run_date == day, Job.auto_caption != "",
                                Job.status.in_([JobStatus.scheduled, JobStatus.failed]), Job.media_id.isnot(None))
            .order_by(Job.sort_order, Job.id).all())
    for j in jobs:
        if kind_of(j.action) == "story" or j.media is None or not tags_on(s, j.account):
            continue
        try:
            people_in(s, j.media)
        except FaceError:
            return []
        for f in s.query(Face).filter(Face.media_id == j.media_id).order_by(Face.size.desc()):
            p = s.get(Person, f.person_id)
            if p is None or p.role or p.id in seen:
                continue
            seen.add(p.id)
            out.append({"face_id": f.id, "person_id": p.id, "job_id": j.id, "media_id": j.media_id, "handle": j.account.handle,
                        "suggestion": p.tag, "known": known})
    return out

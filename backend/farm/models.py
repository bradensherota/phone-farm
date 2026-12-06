from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now()


class Platform(str, enum.Enum):
    instagram = "instagram"
    tiktok = "tiktok"
    x = "x"


class Action(str, enum.Enum):
    ig_reel = "ig_reel"
    ig_trial = "ig_trial"  # a reel with Instagram's "Trial" switch on: shown to non-followers only
    ig_story = "ig_story"
    tt_post = "tt_post"
    tt_story = "tt_story"
    x_post = "x_post"


# What each action needs. `media`: "video" | "any". `link`: whether the flow adds a link sticker.
ACTIONS: dict[Action, dict] = {
    Action.ig_reel: {"platform": Platform.instagram, "label": "Reel", "media": "video", "link": False, "rank": 0},
    Action.ig_trial: {"platform": Platform.instagram, "label": "Trial reel", "media": "video", "link": False, "rank": 1},
    Action.ig_story: {"platform": Platform.instagram, "label": "Story", "media": "any", "link": True, "rank": 2},
    Action.tt_post: {"platform": Platform.tiktok, "label": "Post", "media": "video", "link": False, "rank": 0},
    Action.tt_story: {"platform": Platform.tiktok, "label": "Story", "media": "any", "link": True, "rank": 1},
    Action.x_post: {"platform": Platform.x, "label": "Post", "media": "any", "link": False, "rank": 0},
}


class AccountStatus(str, enum.Enum):
    active = "active"
    paused = "paused"
    banned = "banned"


class JobStatus(str, enum.Enum):
    scheduled = "scheduled"
    running = "running"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # udid, or "sim-..." for simulated
    name: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String, default="")
    kind: Mapped[str] = mapped_column(String, default="sim")  # "sim" | "ios"
    routine_start: Mapped[str] = mapped_column(String, default="10:00")  # HH:MM local
    gap_min_s: Mapped[int] = mapped_column(Integer, default=0)  # seconds between actions: none by default, back to back
    gap_max_s: Mapped[int] = mapped_column(Integer, default=0)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    parked: Mapped[bool] = mapped_column(Boolean, default=False)  # runner stopped by hand (Disconnect); nothing restarts it until Connect / a job
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    story_album: Mapped[str] = mapped_column(String, default="Stories")  # Photos album the flows pick from when the item is in it
    queue_album: Mapped[str] = mapped_column(String, default="Farm Queue")  # album the app fills with scheduled items and empties after posting
    x_album: Mapped[str] = mapped_column(String, default="X Queue")  # Photos album X posts are picked from (X has its own: what goes there differs from Instagram)
    prepare_lead_min: Mapped[int] = mapped_column(Integer, default=60)  # fill the queue album this many minutes before the routine
    passcode: Mapped[str] = mapped_column(String, default="")  # lock-screen passcode, typed by the runner to wake the phone (local DB only)
    album_sorts: Mapped[str] = mapped_column(Text, default="{}")  # JSON: album title -> {"by": "date"|"custom", "ascending": bool}, read from the phone at sync
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    accounts: Mapped[list[Account]] = relationship(
        back_populates="device", cascade="all, delete-orphan", order_by="Account.sort_order"
    )
    media: Mapped[list[MediaItem]] = relationship(back_populates="device", cascade="all, delete-orphan")

    def work_albums(self) -> list[str]:
        """The Photos albums the app works with on this phone (queue, stories, X). Nothing else
        on the roll is pulled or shown."""
        out: list[str] = []
        for n in (self.queue_album, self.story_album, self.x_album if self.x_album is not None else "X Queue"):
            n = (n or "").strip()
            if n and n not in out:
                out.append(n)
        return out

    def albums_for(self, platform) -> list[str]:
        """Album(s) a job on this platform takes its media from: X has its own album, the
        others share the queue and story albums."""
        if getattr(platform, "value", platform) == "x":
            n = (self.x_album if self.x_album is not None else "X Queue").strip()
            return [n] if n else []
        return [n for n in ((self.queue_album or "").strip(), (self.story_album or "").strip()) if n]


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    platform: Mapped[Platform] = mapped_column(Enum(Platform))
    handle: Mapped[str] = mapped_column(String)
    status: Mapped[AccountStatus] = mapped_column(Enum(AccountStatus), default=AccountStatus.active)
    story_link: Mapped[str] = mapped_column(String, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # how many reels / trial reels the fill screen plans per day (stories are always one a day);
    # extra ones wait their turn: "Run day" starts one of each kind per press
    reels_per_day: Mapped[int] = mapped_column(Integer, default=1)
    trials_per_day: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device] = relationship(back_populates="accounts")
    jobs: Mapped[list[Job]] = relationship(back_populates="account", cascade="all, delete-orphan")


class MediaItem(Base):
    """A photo or video that exists in the phone's camera roll (synced from the device)."""

    __tablename__ = "media"
    __table_args__ = (UniqueConstraint("device_id", "filename", name="uq_media_device_file"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # "photo" | "video"
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)  # capture/added time on device
    thumb_path: Mapped[str] = mapped_column(String, default="")
    hover_path: Mapped[str] = mapped_column(String, default="")  # silent 320px hover clip on the Mac ("" = not yet, "skip" = can't)
    present: Mapped[bool] = mapped_column(Boolean, default=True)  # false once it disappears from the roll
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    probed: Mapped[bool] = mapped_column(Boolean, default=False)  # capture date/duration read from the file itself
    added_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when it entered the library: the gallery's sort key
    albums: Mapped[str] = mapped_column(String, default="")  # '|'-joined user album titles this item is in
    faces_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when the clip was last looked through for faces (the people list)

    device: Mapped[Device] = relationship(back_populates="media")


class Job(Base):
    """One planned action: a reel, a story, a post, for one account on one day."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    action: Mapped[Action] = mapped_column(Enum(Action))
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id", ondelete="SET NULL"), nullable=True)
    caption: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String, default="")
    link_text: Mapped[str] = mapped_column(String, default="")
    run_date: Mapped[date] = mapped_column(Date, index=True)
    run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # explicit time, else device routine
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.scheduled, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    screenshot_path: Mapped[str] = mapped_column(String, default="")
    group_key: Mapped[str] = mapped_column(String, default="")  # "allstories:<origin account id>:<date>" for fan-out stories
    group_scope: Mapped[str] = mapped_column(String, default="")  # "" | "phone" | "all" (every Instagram account on every phone)
    # for a copy on another phone: the origin's media, matched on that phone by capture time
    origin_media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id", ondelete="SET NULL"), nullable=True)
    last_stage: Mapped[str] = mapped_column(String, default="")  # last stage that passed (open/pick/compose/post)
    failed_stage: Mapped[str] = mapped_column(String, default="")  # stage that broke on the last attempt
    run_stage: Mapped[str] = mapped_column(String, default="")  # manual request: which stage
    run_mode: Mapped[str] = mapped_column(String, default="")  # manual request: only | from | restart
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # last time a dry run of this job reached the final button; the job stays planned (nothing went out)
    dry_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # auto captions: "" = the text is the owner's own (or there is none); "pending" = saved empty with
    # the switch on, still to be written; "done" = written by the app; "generic" = the writer couldn't
    # do this clip, so a stock line from the account's history stands in. `auto_note` says why, or
    # that the clip has a face he hasn't been asked about.
    auto_caption: Mapped[str] = mapped_column(String, default="")
    auto_note: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    account: Mapped[Account] = relationship(back_populates="jobs")
    media: Mapped[MediaItem | None] = relationship(foreign_keys=[media_id])
    logs: Mapped[list[JobLog]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobLog.id"
    )


class JobLog(Base):
    __tablename__ = "job_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    level: Mapped[str] = mapped_column(String, default="info")
    message: Mapped[str] = mapped_column(Text)

    job: Mapped[Job] = relationship(back_populates="logs")


class CaptionFeedback(Base):
    """A verdict from the caption test page: what the app suggested for a clip on an account,
    whether that was right, and the caption the owner would have used instead. Right ones and
    corrections are the first examples the writer learns that account's style from."""

    __tablename__ = "caption_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String)  # "reel" (reels, trial reels, posts) | "story" (the link sticker text)
    style: Mapped[str] = mapped_column(String, default="own")  # which way of writing the verdict is about: "own" | "playful"
    media_id: Mapped[int | None] = mapped_column(ForeignKey("media.id", ondelete="SET NULL"), nullable=True)
    suggested: Mapped[str] = mapped_column(Text, default="")
    verdict: Mapped[str] = mapped_column(String)  # "good" | "bad"
    correction: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Person(Base):
    """Someone who appears in the clips, as grouped by the face matcher on this Mac. The owner
    says who each one is: himself, a person with an @tag, a person he doesn't tag, or not a
    person worth tracking. Until he has, the person is "new"."""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String, default="")  # "" (new) | "owner" | "tagged" | "untagged" | "ignore"
    # handle without the @: his answer when role is "tagged"; on a new person, the handle his own
    # past captions point to (offered to him, not used until he confirms)
    tag: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    faces: Mapped[list["Face"]] = relationship(back_populates="person", cascade="all, delete-orphan")


class Face(Base):
    """One person as seen in one clip: the averaged face signature from its thumbnail and
    frames, and a small crop to show. Never leaves this Mac."""

    __tablename__ = "faces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), index=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id", ondelete="CASCADE"), index=True)
    embedding: Mapped[bytes] = mapped_column(LargeBinary)  # 128 float32, unit length
    crop_path: Mapped[str] = mapped_column(String, default="")
    seen: Mapped[int] = mapped_column(Integer, default=1)   # in how many of the clip's pictures
    size: Mapped[int] = mapped_column(Integer, default=0)   # widest face, in pixels
    # True when the owner himself said who this is in this clip (a caption of his naming one handle, or
    # an answer about this very clip): only such faces define what a person looks like to the matcher
    sure: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    person: Mapped[Person] = relationship(back_populates="faces")


class DaySchedule(Base):
    """Per phone, per day: when that day's queue starts (overrides the phone's routine_start)."""

    __tablename__ = "day_schedules"
    __table_args__ = (UniqueConstraint("device_id", "run_date", name="uq_day_schedule"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    run_date: Mapped[date] = mapped_column(Date, index=True)
    start: Mapped[str] = mapped_column(String)  # HH:MM local


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


DEFAULT_SETTINGS: dict[str, str] = {
    "runner_enabled": "true",
    "pace_multiplier": "1.0",  # multiplies device gaps; set low while testing with simulated phones
    "sim_step_seconds": "0.6",  # how long each simulated step takes
    "sim_failure_rate": "0.0",  # 0..1, inject failures to test retry/alerts
    "max_attempts": "2",
    "dry_run": "false",  # true = flows stop right before the final Post/Share button
    "x_full_list": "false",  # X: true = always open the X album through the picker's full album list (slower; for a phone where the album's tile is unreliable)
    "fast_taps": "true",  # X: after the first (learning) run on a phone, tap the remembered button spots instead of looking each one up
    "default_link_instagram": "",  # story link a new Instagram account gets when none is given (set yours in Settings)
    "default_link_tiktok": "",  # same for TikTok
    "auto_start": "false",  # true = a day's queue starts by itself at its start time; false = you press "Start today"
    "tiktok_stories": "false",  # false = TikTok stories can't be planned and never run (link stickers are broken on the 17)
    "sleep_after_queue": "false",  # true = lock the phone when its day's queue is done (the runner has died twice while locked; keep off until that's solved)
    "queue_auto": "false",  # true = the app fills/empties the queue album itself; false = you manage the album on the phone
    "disconnect_after_queue": "true",
    "apple_team_id": "",
    "your_name": "",  # shown to Braden next to this Mac in his list of installs
    "license_state": "",  # last answer from the license service (json)
    "auto_captions": "false",  # true = a post saved with no caption (a story: no link text) gets one written in its account's style
    "require_blocks": "true",  # a kind of post on an account only runs inside `block_days` consecutive planned days of that kind
    "block_days": "4",  # 10-character Apple team ID used to sign the phone runner; blank = detect from Xcode's signed-in Apple ID  # true = stop the phone's runner (the "Automation Running" overlay) when its day's queue is done
}

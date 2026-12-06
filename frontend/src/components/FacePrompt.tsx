import { createContext, useCallback, useContext, useState } from "react";
import type { WaitingFace } from "../lib/api";
import { api } from "../lib/api";
import { useToast } from "./common";

// Before a day runs: anyone in its app-captioned reels the owner hasn't been asked about yet is
// shown here, one at a time, so the caption gets the right @tag (or none) before it posts.
type CheckFn = (deviceIds: string[], day: string) => Promise<boolean>;  // false = he cancelled the run
const Ctx = createContext<CheckFn>(async () => true);
export const useFaceCheck = () => useContext(Ctx);

export function FaceCheckProvider({ children }: { children: React.ReactNode }) {
  const toast = useToast();
  const [q, setQ] = useState<{ items: WaitingFace[]; at: number; resolve: (v: boolean) => void } | null>(null);
  const [tag, setTag] = useState("");
  const [busy, setBusy] = useState(false);

  const check: CheckFn = useCallback(async (deviceIds, day) => {
    let items: WaitingFace[] = [];
    try {
      for (const id of deviceIds) items = items.concat(await api.peopleWaiting(id, day));
    } catch { return true; }  // the matcher being unavailable never blocks a run
    if (!items.length) return true;
    setTag("");
    return new Promise<boolean>((resolve) => setQ({ items, at: 0, resolve }));
  }, []);

  const next = () => {
    setTag("");
    setQ((cur) => {
      if (!cur) return cur;
      if (cur.at + 1 >= cur.items.length) { cur.resolve(true); return null; }
      return { ...cur, at: cur.at + 1 };
    });
  };
  const answer = async (role: "owner" | "tagged" | "untagged" | "ignore", handle = "") => {
    if (!q) return;
    setBusy(true);
    try { await api.faceAnswer(q.items[q.at].face_id, role, handle); next(); }
    catch (e: any) { toast(e.message, "err"); }
    finally { setBusy(false); }
  };
  const cancel = () => { q?.resolve(false); setQ(null); };
  const it = q ? q.items[q.at] : null;

  return (
    <Ctx.Provider value={check}>
      {children}
      {q && it && (
        <div className="modal-bg" style={{ zIndex: 55 }}>
          <div className="modal" style={{ width: "min(520px, 94vw)" }}>
            <div className="modal-head"><b>Who is this?</b><span className="small dim" style={{ marginLeft: 8 }}>{q.at + 1} of {q.items.length} · in a reel planned on @{it.handle}</span></div>
            <div className="modal-body" style={{ padding: 20 }}>
              <div className="row" style={{ gap: 14, alignItems: "flex-start" }}>
                <img src={`/api/people/face/${it.face_id}.jpg`} style={{ width: 150, height: 150, objectFit: "cover", borderRadius: 12, background: "#000" }} />
                <img src={`/api/media/${it.media_id}/thumb.jpg`} style={{ height: 150, borderRadius: 12, background: "#000" }} />
              </div>
              <div className="small dim" style={{ marginTop: 12 }}>This person hasn't been named yet. The reel's caption gets their tag only if you give one.</div>
              {it.suggestion && <div style={{ marginTop: 10 }}><button className="btn primary" disabled={busy} onClick={() => answer("tagged", it.suggestion)}>It's @{it.suggestion}</button></div>}
              {it.known.filter((k) => k !== it.suggestion).length > 0 && (
                <div className="row" style={{ marginTop: 10, gap: 6, flexWrap: "wrap" }}>
                  {it.known.filter((k) => k !== it.suggestion).map((k) => <button key={k} className="btn sm" disabled={busy} onClick={() => answer("tagged", k)}>@{k}</button>)}
                </div>
              )}
              <div className="row" style={{ marginTop: 10, gap: 6 }}>
                <input className="input" style={{ flex: 1, minWidth: 0 }} placeholder="Someone new: @handle" value={tag} onChange={(e) => setTag(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && tag.trim()) answer("tagged", tag); }} />
                <button className="btn" disabled={busy || !tag.trim()} onClick={() => answer("tagged", tag)}>Save tag</button>
              </div>
              <div className="row" style={{ marginTop: 10, gap: 6, flexWrap: "wrap" }}>
                <button className="btn sm" disabled={busy} onClick={() => answer("owner")}>That's me</button>
                <button className="btn sm" disabled={busy} title="A real person you don't tag" onClick={() => answer("untagged")}>No tag</button>
                <button className="btn sm ghost" disabled={busy} title="Not someone to track" onClick={() => answer("ignore")}>Ignore</button>
              </div>
            </div>
            <div className="modal-foot">
              <button className="btn ghost" onClick={cancel}>Cancel the run</button>
              <button className="btn" disabled={busy} title="Run without naming this person: the caption posts without their tag" onClick={next}>Skip, run without a tag</button>
            </div>
          </div>
        </div>
      )}
    </Ctx.Provider>
  );
}

import { useEffect, useMemo, useRef, useState } from "react";
import type { CaptionClip, CaptionKind, CaptionResult, CaptionStyle } from "../lib/api";
import { api } from "../lib/api";
import { PlatformIcon, usePoll, useToast } from "../components/common";

type Verdict = "good" | "bad" | null;
interface Row { clip: CaptionClip; result: CaptionResult | null; other: CaptionResult | null; error: string; verdict: Verdict; correction: string; saved: boolean }
type Mode = CaptionStyle | "both";  // both = the two styles side by side on the same clips, to choose between them

const money = (n: number) => (n < 0.01 ? `${(n * 100).toFixed(2)}¢` : `$${n.toFixed(2)}`);

export default function CaptionsPage() {
  const toast = useToast();
  const { data: devices } = usePoll(api.devices, 15000);
  const accounts = useMemo(() => (devices || []).flatMap((d) => d.accounts.map((a) => ({ ...a, device_name: d.name }))), [devices]);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [kind, setKind] = useState<CaptionKind>("reel");
  const [mode, setMode] = useState<Mode>("own");
  const style: CaptionStyle = kind === "story" || mode === "both" ? "own" : mode;   // the style the note box and the verdicts belong to
  const both = kind === "reel" && mode === "both";
  const [source, setSource] = useState<"new" | "past">("past");
  const [count, setCount] = useState(8);
  const [status, setStatus] = useState<{ ready: boolean; model: string; key_file: string; guide: string; examples: number; account_style: CaptionStyle } | null>(null);
  const [guide, setGuide] = useState("");
  const [rows, setRows] = useState<Row[]>([]);
  const [running, setRunning] = useState(false);
  const run = useRef(0);

  useEffect(() => { if (accountId === null && accounts.length) setAccountId(accounts[0].id); }, [accounts, accountId]);
  useEffect(() => {
    if (accountId === null) return;
    api.captionStatus(accountId, kind, style).then((s) => { setStatus(s); setGuide(s.guide); }).catch(() => {});
  }, [accountId, kind, style]);

  useEffect(() => {  // a newly picked account starts on the style saved for it
    if (accountId === null) return;
    api.captionStatus(accountId, "reel").then((s) => setMode(s.account_style)).catch(() => {});
  }, [accountId]);
  const STYLE_NAME: Record<CaptionStyle, string> = { own: "Past style", playful: "Longer, comedic" };
  const keepStyle = async () => {
    if (accountId === null || mode === "both") return;
    try { const r = await api.captionStyle(accountId, mode); setStatus((s) => (s ? { ...s, account_style: r.account_style } : s)); toast(`@${account?.handle}: reels will use ${STYLE_NAME[mode]}`); }
    catch (e: any) { toast(e.message, "err"); }
  };

  const patch = (i: number, p: Partial<Row>) => setRows((cur) => cur.map((r, n) => (n === i ? { ...r, ...p } : r)));

  const start = async () => {
    if (accountId === null) return;
    const mine = ++run.current;
    setRunning(true);
    try {
      const clips = await api.captionCandidates(accountId, kind, source, count);
      if (!clips.length) toast(source === "past" ? "No past posts with a caption and a thumbnail on this account." : "No unused album clips with a thumbnail for this account.", "err");
      setRows(clips.map((clip) => ({ clip, result: null, other: null, error: "", verdict: null, correction: "", saved: false })));
      const used: string[] = [];  // one at a time, each told what the run has already used, so a batch doesn't repeat itself
      const usedOther: string[] = [];
      for (let i = 0; i < clips.length; i++) {
        if (run.current !== mine) return;
        try {
          const result = await api.captionSuggest({ account_id: accountId, kind, media_id: clips[i].media_id, avoid: used, past: source === "past", style });
          if (run.current !== mine) return;
          used.push(result.caption);
          patch(i, { result });
          if (both) {
            const other = await api.captionSuggest({ account_id: accountId, kind, media_id: clips[i].media_id, avoid: usedOther, past: source === "past", style: "playful" });
            if (run.current !== mine) return;
            usedOther.push(other.caption);
            patch(i, { other });
          }
        } catch (e: any) {
          if (run.current !== mine) return;
          patch(i, { error: e.message });
          if (i === 0) break;  // a setup problem (no key, nothing to learn from): the rest would fail the same way
        }
      }
    } catch (e: any) { toast(e.message, "err"); }
    finally { if (run.current === mine) setRunning(false); }
  };

  const judge = async (i: number, verdict: "good" | "bad", correction = "") => {
    const r = rows[i];
    if (accountId === null || !r.result) return;
    try {
      await api.captionFeedback({ account_id: accountId, kind, media_id: r.clip.media_id, suggested: r.result.caption, verdict, correction, style });
      patch(i, { verdict, correction, saved: true });
    } catch (e: any) { toast(e.message, "err"); }
  };

  const saveGuide = async () => {
    if (accountId === null) return;
    try { await api.captionGuide(accountId, kind, guide, style); setStatus((s) => (s ? { ...s, guide } : s)); toast("Note saved"); }
    catch (e: any) { toast(e.message, "err"); }
  };

  const done = rows.filter((r) => r.result);
  const cost = rows.reduce((n, r) => n + (r.result?.cost || 0) + (r.other?.cost || 0), 0);
  const reset = () => { setRows([]); run.current++; setRunning(false); };
  const good = rows.filter((r) => r.verdict === "good").length;
  const judged = rows.filter((r) => r.verdict).length;
  const account = accounts.find((a) => a.id === accountId);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Caption test</h1>
          <div className="sub">Have captions written in an account's own style and mark which are right. Nothing here is saved to a post.</div>
        </div>
      </div>

      {status && !status.ready && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-body">
            <b>No Anthropic API key on this Mac yet</b>
            <div className="small dim" style={{ marginTop: 6 }}>Create a key at console.anthropic.com, copy it, then run this in Terminal: <span className="mono">pbpaste &gt; ~/.phonefarm-anthropic-key &amp;&amp; chmod 600 ~/.phonefarm-anthropic-key</span></div>
          </div>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-body">
          <div className="row" style={{ flexWrap: "wrap", gap: 12, alignItems: "flex-end" }}>
            <div className="field">
              <label>Account</label>
              <select className="select" value={accountId ?? ""} onChange={(e) => { setAccountId(Number(e.target.value)); reset(); }}>
                {accounts.map((a) => <option key={a.id} value={a.id}>@{a.handle} · {a.platform} · {a.device_name}</option>)}
              </select>
            </div>
            <div className="field">
              <label>Write</label>
              <div className="row">
                {(["reel", "story"] as const).map((k) => (
                  <button key={k} className={`btn sm ${kind === k ? "" : "ghost"}`} onClick={() => { setKind(k); reset(); }}>{k === "reel" ? "Reel captions" : "Story link text"}</button>
                ))}
              </div>
            </div>
            {kind === "reel" && (
              <div className="field">
                <label>Style</label>
                <div className="row">
                  <button className={`btn sm ${mode === "own" ? "" : "ghost"}`} title="The way this account has always captioned" onClick={() => { setMode("own"); reset(); }}>Past style</button>
                  <button className={`btn sm ${mode === "playful" ? "" : "ghost"}`} title="One longer, light-hearted sentence about what happens in the clip" onClick={() => { setMode("playful"); reset(); }}>Longer, comedic</button>
                  <button className={`btn sm ${mode === "both" ? "" : "ghost"}`} title="Both on the same clips, to choose between them" onClick={() => { setMode("both"); reset(); }}>Both, side by side</button>
                </div>
              </div>
            )}
            <div className="field">
              <label>On</label>
              <div className="row">
                <button className={`btn sm ${source === "past" ? "" : "ghost"}`} title="Clips you already captioned here: your own caption is hidden from the writer and shown next to its answer" onClick={() => setSource("past")}>Past posts (compare)</button>
                <button className={`btn sm ${source === "new" ? "" : "ghost"}`} title="Album clips this account hasn't used yet" onClick={() => setSource("new")}>New clips</button>
              </div>
            </div>
            <div className="field">
              <label>How many</label>
              <input className="input" type="number" min={1} max={30} style={{ width: 80 }} value={count} onChange={(e) => setCount(Math.max(1, Math.min(30, Number(e.target.value) || 1)))} />
            </div>
            <button className="btn primary" disabled={running || accountId === null || !status?.ready} onClick={start}>{running ? "Writing…" : "Write captions"}</button>
          </div>
          <div className="small dim" style={{ marginTop: 10 }}>
            {account && style === "own" && <><PlatformIcon platform={account.platform} /> @{account.handle}: {status?.examples ?? "…"} past {kind === "story" ? "story texts" : "captions"} to learn from{status && status.examples < 10 ? " (thin: add a note below, or mark a few results)" : ""}. </>}
            {account && style === "playful" && <><PlatformIcon platform={account.platform} /> @{account.handle}: {status?.examples ?? "…"} lines you approved so far. The writer also looks at a few frames from each clip. </>}
            {status?.model && <>Writer: {status.model}.</>}
            {kind === "reel" && status && account && <> Saved for @{account.handle}'s reels: <b style={{ color: "var(--text)" }}>{STYLE_NAME[status.account_style]}</b>.{mode !== "both" && mode !== status.account_style && <> <button className="btn sm" style={{ marginLeft: 6 }} onClick={keepStyle}>Use {STYLE_NAME[mode]} for this account</button></>}</>}
          </div>
          <div className="field" style={{ marginTop: 12 }}>
            <label>{kind === "story" ? "Your note for the writer (stories, all accounts)" : style === "playful" ? "The voice you want (longer comedic style, all accounts)" : `Your note for the writer (@${account?.handle || "…"}, past style)`}</label>
            <textarea className="textarea" style={{ minHeight: 64 }} value={guide} onChange={(e) => setGuide(e.target.value)}
              placeholder={kind === "story" ? "e.g. Solo photo: Click here to text me. Two people: Click here for a preview. Video: Click here to watch the stream." : "e.g. One or two words, slang, sometimes all caps. Never describe the video."} />
            {guide !== (status?.guide || "") && <div className="row"><button className="btn sm" onClick={saveGuide}>Save note</button></div>}
          </div>
        </div>
      </div>

      {rows.length > 0 && (
        <div className="small dim" style={{ marginBottom: 10 }}>
          {done.length}/{rows.length} written · cost so far {money(cost)}{done.length ? ` (${money(cost / done.length)} per clip)` : ""}{judged ? ` · ${good}/${judged} marked right` : ""}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 14 }}>
        {rows.map((r, i) => (
          <div key={r.clip.media_id} className="card" style={{ overflow: "hidden" }}>
            <div style={{ aspectRatio: "9 / 12", background: "#000" }}>
              <img src={`/api/media/${r.clip.media_id}/thumb.jpg`} style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }} />
            </div>
            <div className="card-body" style={{ padding: 12 }}>
              <div className="small dim">{r.clip.filename.split("/").pop()} · {r.clip.media_kind}{r.result ? ` · saw ${r.result.people} ${r.result.people === 1 ? "person" : "people"}` : ""}</div>
              {r.error ? <div className="small" style={{ color: "var(--red)", marginTop: 6 }}>{r.error}</div>
                : !r.result ? <div className="small dim" style={{ marginTop: 6 }}>{running ? "Writing…" : "Not written"}</div>
                : (
                  <>
                    {both && <div className="small dim" style={{ marginTop: 6 }}>Past style</div>}
                    <div style={{ marginTop: both ? 0 : 6, fontSize: 15, fontWeight: 600 }}>{r.result.caption}</div>
                    {both && <><div className="small dim" style={{ marginTop: 8 }}>Longer, comedic</div><div style={{ fontSize: 15, fontWeight: 600 }}>{r.other ? r.other.caption : <span className="dim">Writing…</span>}</div></>}
                    {!both && r.result.tags.length > 0 && <div className="small" style={{ marginTop: 2, color: "var(--blue)" }}>{r.result.tags.map((t) => `@${t}`).join(" ")}</div>}
                    {r.result.new_people > 0 && <div className="small" style={{ color: "var(--amber)", marginTop: 2 }}>{r.result.new_people} new {r.result.new_people === 1 ? "face" : "faces"} in this clip: say who on the People page</div>}
                    {r.result.generic && <div className="small" style={{ color: "var(--amber)" }} title={r.result.why}>Generic line: the writer couldn't do this one ({r.result.why})</div>}
                    {r.clip.actual && <div className="small dim" style={{ marginTop: 4 }}>You wrote: <span style={{ color: "var(--text)" }}>{r.clip.actual}</span></div>}
                    {!both && <div className="row" style={{ marginTop: 10, gap: 6 }}>
                      <button className={`btn sm ${r.verdict === "good" ? "primary" : ""}`} onClick={() => judge(i, "good")}>Right</button>
                      <button className={`btn sm ${r.verdict === "bad" ? "danger" : ""}`} onClick={() => patch(i, { verdict: "bad", saved: false, correction: r.correction || r.clip.actual })}>Wrong</button>
                      {r.saved && <span className="small dim">saved</span>}
                    </div>}
                    {!both && r.verdict === "bad" && (
                      <div className="row" style={{ marginTop: 8, gap: 6 }}>
                        <input className="input" style={{ flex: 1, minWidth: 0 }} placeholder="What it should have been" value={r.correction}
                          onChange={(e) => patch(i, { correction: e.target.value, saved: false })}
                          onKeyDown={(e) => { if (e.key === "Enter") judge(i, "bad", r.correction); }} />
                        {!r.saved && <button className="btn sm" onClick={() => judge(i, "bad", r.correction)}>Save</button>}
                      </div>
                    )}
                  </>
                )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

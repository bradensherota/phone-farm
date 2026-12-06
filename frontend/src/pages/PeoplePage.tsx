import { useEffect, useState } from "react";
import type { PeopleList, PersonRow } from "../lib/api";
import { api } from "../lib/api";
import { useToast } from "../components/common";

const SAID: Record<PersonRow["role"], string> = { "": "New", owner: "You", tagged: "Tagged", untagged: "No tag", ignore: "Ignored" };

function PersonCard({ p, onAnswer }: { p: PersonRow; onAnswer: (role: PersonRow["role"], tag?: string) => void }) {
  const [tag, setTag] = useState(p.tag);
  const [editing, setEditing] = useState(!p.role);
  useEffect(() => { setTag(p.tag); setEditing(!p.role); }, [p.role, p.tag]);
  return (
    <div className="card" style={{ overflow: "hidden" }}>
      <div style={{ display: "flex", gap: 4, padding: 10, flexWrap: "wrap" }}>
        {p.faces.map((f) => <img key={f} src={`/api/people/face/${f}.jpg`} style={{ width: 62, height: 62, objectFit: "cover", borderRadius: 8, background: "#000" }} />)}
      </div>
      <div className="card-body" style={{ padding: 12, paddingTop: 0 }}>
        <div className="row" style={{ gap: 8 }}>
          <b>{p.role === "tagged" ? `@${p.tag}` : SAID[p.role]}</b>
          <span className="small dim">in {p.clips} {p.clips === 1 ? "clip" : "clips"}</span>
          <span className="grow" />
          {p.role && !editing && <button className="btn sm ghost" onClick={() => setEditing(true)}>Change</button>}
        </div>
        {editing && (
          <>
            {p.probably_you && <div className="small dim" style={{ marginTop: 6 }}>In most of your clips, so this is probably you. <button className="btn sm" style={{ marginLeft: 4 }} onClick={() => onAnswer("owner")}>That's me</button></div>}
            {p.suggestion && <div className="small dim" style={{ marginTop: 6 }}>In {p.suggestion.clips} {p.suggestion.clips === 1 ? "clip" : "clips"} you captioned with @{p.suggestion.tag}. <button className="btn sm" style={{ marginLeft: 4 }} onClick={() => onAnswer("tagged", p.suggestion!.tag)}>Use @{p.suggestion.tag}</button></div>}
            <div className="row" style={{ marginTop: 8, gap: 6 }}>
              <input className="input" style={{ flex: 1, minWidth: 0 }} placeholder="@handle" value={tag} onChange={(e) => setTag(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && tag.trim()) onAnswer("tagged", tag); }} />
              <button className="btn sm primary" disabled={!tag.trim()} onClick={() => onAnswer("tagged", tag)}>Save tag</button>
            </div>
            <div className="row" style={{ marginTop: 8, gap: 6, flexWrap: "wrap" }}>
              <button className="btn sm" onClick={() => onAnswer("owner")}>That's me</button>
              <button className="btn sm" title="A real person in your clips that you don't tag" onClick={() => onAnswer("untagged")}>No tag</button>
              <button className="btn sm ghost" title="Not someone to track: a passer-by, a poster, a wrong match" onClick={() => onAnswer("ignore")}>Ignore</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export default function PeoplePage() {
  const toast = useToast();
  const [data, setData] = useState<PeopleList | null>(null);
  const load = () => api.people().then(setData).catch((e) => toast(e.message, "err"));
  useEffect(() => { load(); }, []);
  useEffect(() => {  // follow a running scan
    if (!data?.scan.running) return;
    const t = window.setInterval(load, 2000);
    return () => window.clearInterval(t);
  }, [data?.scan.running]);
  const run = async (fn: () => Promise<PeopleList>) => { try { setData(await fn()); } catch (e: any) { toast(e.message, "err"); } };
  if (!data) return <div className="page"><div className="empty">Loading…</div></div>;
  const fresh = data.people.filter((p) => !p.role);
  const known = data.people.filter((p) => p.role && p.role !== "ignore");
  const ignored = data.people.filter((p) => p.role === "ignore");
  const grid = { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))", gap: 14 } as const;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>People</h1>
          <div className="sub">Who appears in your clips, so reel captions can carry the right @tags. Faces are matched on this Mac and never leave it.</div>
        </div>
        <div className="row">
          <span className="small dim">{data.scan.running ? `Looking through clips… ${data.scan.done}/${data.scan.total}` : data.scan.error ? data.scan.error : data.scan.waiting ? `${data.scan.waiting} clips not looked through yet` : "All clips on this Mac are looked through"}</span>
          <button className="btn primary" disabled={data.scan.running || !data.scan.waiting} onClick={() => run(api.peopleScan)}>{data.scan.running ? "Scanning…" : "Scan clips"}</button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 18 }}>
        <div className="card-body">
          <b>Which accounts add tags to reels</b>
          <div className="row" style={{ flexWrap: "wrap", gap: 8, marginTop: 8 }}>
            {data.accounts.map((a) => (
              <button key={a.id} className={`btn sm ${a.tags_on ? "" : "ghost"}`} title={`${a.device}: ${a.tags_on ? "tags are added" : "no tags"}`} onClick={() => run(() => api.accountTags(a.id, !a.tags_on))}>
                {a.tags_on ? "✓ " : ""}@{a.handle}
              </button>
            ))}
          </div>
        </div>
      </div>

      {fresh.length > 0 && <>
        <h3 style={{ margin: "0 0 10px" }}>New faces ({fresh.length})</h3>
        <div style={{ ...grid, marginBottom: 22 }}>{fresh.map((p) => <PersonCard key={p.id} p={p} onAnswer={(role, tag) => run(() => api.personAnswer(p.id, role, tag))} />)}</div>
      </>}
      {known.length > 0 && <>
        <h3 style={{ margin: "0 0 10px" }}>Known</h3>
        <div style={{ ...grid, marginBottom: 22 }}>{known.map((p) => <PersonCard key={p.id} p={p} onAnswer={(role, tag) => run(() => api.personAnswer(p.id, role, tag))} />)}</div>
      </>}
      {ignored.length > 0 && <>
        <h3 className="dim" style={{ margin: "0 0 10px" }}>Ignored ({ignored.length})</h3>
        <div style={grid}>{ignored.map((p) => <PersonCard key={p.id} p={p} onAnswer={(role, tag) => run(() => api.personAnswer(p.id, role, tag))} />)}</div>
      </>}
      {data.people.length === 0 && <div className="empty">No faces yet. Press Scan clips.</div>}
    </div>
  );
}

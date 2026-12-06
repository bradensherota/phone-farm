import { useMemo, useState } from "react";
import { useFaceCheck } from "../components/FacePrompt";
import type { Account, Device, Job } from "../lib/api";
import { actionMeta, addDays, api, fmtHHMM, scheduleApi, startOfWeek, thumbUrl, TIME_SLOTS, ymd } from "../lib/api";
import type { DayStart } from "../lib/api";
import { Pill, PlatformIcon, StatusDot, useConfirm, usePoll, useToast } from "../components/common";
import { inJobAlbum, jobAlbum } from "../components/MediaPicker";
import PlanDrawer from "../components/PlanDrawer";
import AccountFill, { type RollAnchor } from "../components/AccountFill";

export default function PlannerPage() {
  const [weekStart, setWeekStart] = useState(() => startOfWeek(new Date()));
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart, i)), [weekStart]);
  const start = ymd(days[0]);
  const end = ymd(days[6]);
  const today = ymd(new Date());

  const { data: devices } = usePoll(api.devices, 5000);
  const { data: settings } = usePoll(api.settings, 10000);
  const autoStart = settings?.auto_start === "true";
  const { data: jobs, reload } = usePoll(() => api.jobs({ start, end }), 4000, [start, end]);
  const { data: starts, reload: reloadStarts } = usePoll(() => scheduleApi.get(start, end), 10000, [start, end]);
  const startFor = (deviceId: string, day: string) => (starts || []).find((x: DayStart) => x.device_id === deviceId && x.run_date === day)?.start || "";
  const setStart = async (deviceId: string, day: string, value: string) => { await scheduleApi.put(deviceId, day, value); reloadStarts(); };
  const [sel, setSel] = useState<{ account: Account; device: Device; date: string } | null>(null);
  // click an account's handle: fill its coming days in one go (clips in order, captions inline)
  const [fill, setFill] = useState<{ account: Account; device: Device; at?: RollAnchor } | null>(null);
  const flat = useMemo(() => (devices || []).flatMap((d) => d.accounts.filter((a) => a.status === "active").map((a) => ({ account: a, device: d }))), [devices]);
  const nextOf = (a: Account) => { const i = flat.findIndex((x) => x.account.id === a.id); return i >= 0 && i + 1 < flat.length ? flat[i + 1] : null; };
  const toast = useToast();
  const ask = useConfirm();
  const checkFaces = useFaceCheck();
  const runDay = async (device: Device, day: string, count: number, later: number) => {
    if (!(await checkFaces([device.id], day))) return;  // anyone new in the day's app-captioned reels is named first
    const extra = later ? `\n${later} more reel${later === 1 ? "" : "s"} wait for the next press.` : "";
    if (!(await ask(`Start ${device.name}'s next round for ${day} now?\n${count} action(s) will run in order, real posts. The phone is woken first.${extra}`, "Run the day"))) return;
    try {
      const r = await api.runDay(device.id, day);
      const skipped = r.skipped || [];
      const waiting = skipped.filter((x) => x.endsWith("is already waiting its turn")).length;
      const bits = [`Started ${r.started} action(s) on ${device.name}`];
      if (r.resumed) bits.push(waiting ? `phone was paused, now resumed: ${waiting} already in line go out` : "phone was paused, now resumed");
      if (r.remaining) bits.push(`${r.remaining} more wait for the next Run day`);
      // always say why: the first reason in full, the rest as a count
      if (skipped.length) bits.push(skipped.length <= 2 ? skipped.join("; ") : `${skipped[0]}, and ${skipped.length - 1} more skipped`);
      toast(bits.join(" · "), r.started || (r.resumed && waiting) ? "ok" : "err");
      reload();
    } catch (e: any) { toast(e.message, "err"); }
  };

  const byCell = useMemo(() => {
    const m = new Map<string, Job[]>();
    for (const j of jobs || []) {
      const k = `${j.account_id}:${j.run_date}`;
      m.set(k, [...(m.get(k) || []), j]);
    }
    for (const arr of m.values()) arr.sort((a, b) => actionMeta(a.action).rank - actionMeta(b.action).rank);
    return m;
  }, [jobs]);

  // what one press of "Run day" would start on a phone that day (one round, locked ones left out)
  const roundFor = (device: Device, day: string) => {
    const open = device.accounts.filter((a) => a.status !== "banned")
      .flatMap((a) => (byCell.get(`${a.id}:${day}`) || []).filter((j) => j.status !== "done" && j.status !== "running"));
    return { pending: roundOf(open).filter((j) => !j.locked).length, open: open.length };
  };
  const phones = (devices || []).filter((d) => d.kind !== "sim");
  const [busyAll, setBusyAll] = useState("");
  const toConnect = phones.filter((d) => !d.connected && !d.connecting);
  const connectAll = async () => {
    setBusyAll("connect");
    const failed: string[] = [];
    for (const d of toConnect) {
      try { await api.connectDevice(d.id); } catch (e: any) { failed.push(`${d.name}: ${e.message}`); }
    }
    setBusyAll("");
    toast(failed.length ? failed.join("; ") : `Connecting ${toConnect.map((d) => d.name).join(", ")}`, failed.length ? "err" : "ok");
  };
  const runAll = async (day: string) => {
    const due = phones.map((d) => ({ d, n: roundFor(d, day).pending })).filter((x) => x.n > 0);
    if (!due.length) return;
    if (!(await checkFaces(due.map((x) => x.d.id), day))) return;
    const total = due.reduce((n, x) => n + x.n, 0);
    if (!(await ask(`Start the next round for ${day} on ${due.length === 1 ? "1 phone" : `all ${due.length} phones`} now?\n${due.map((x) => `${x.d.name}: ${x.n}`).join("\n")}\n${total} action(s) in all, real posts. The phones are woken first.`, "Run all"))) return;
    setBusyAll(day);
    const bits: string[] = [];
    let started = 0;
    for (const { d } of due) {
      try {
        const r = await api.runDay(d.id, day);
        started += r.started;
        bits.push(`${d.name}: ${r.started} started${r.skipped?.length ? ` (${r.skipped[0]}${r.skipped.length > 1 ? `, +${r.skipped.length - 1} more` : ""})` : ""}`);
      } catch (e: any) { bits.push(`${d.name}: ${e.message}`); }
    }
    setBusyAll("");
    toast(bits.join(" · "), started ? "ok" : "err");
    reload();
  };

  const weekLabel = `${days[0].toLocaleDateString([], { month: "short", day: "numeric" })} – ${days[6].toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" })}`;
  const planned = (jobs || []).length;
  const done = (jobs || []).filter((j) => j.status === "done").length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Week planner</h1>
          <div className="sub">Click any cell to plan that account's day. {planned ? `${done}/${planned} actions done this week.` : ""}</div>
        </div>
        <div className="week-nav">
          <button className="btn" onClick={() => setWeekStart(addDays(weekStart, -7))}>‹</button>
          <span className="label">{weekLabel}</span>
          <button className="btn" onClick={() => setWeekStart(addDays(weekStart, 7))}>›</button>
          <button className="btn ghost" onClick={() => setWeekStart(startOfWeek(new Date()))}>Today</button>
        </div>
      </div>

      <div className="planner">
        <table>
          <thead>
            <tr>
              <th>
                <div>Account</div>
                {phones.length > 0 && (
                  <button className="btn sm run-day" style={{ fontWeight: 500 }} disabled={!toConnect.length || busyAll === "connect"}
                    title={toConnect.length ? `Start the runner on ${toConnect.map((d) => d.name).join(", ")} (plug them in and unlock them first)` : "Every phone is connected or connecting"}
                    onClick={connectAll}>{busyAll === "connect" ? "Connecting…" : toConnect.length ? `Connect all (${toConnect.length})` : "All connected"}</button>
                )}
              </th>
              {days.map((d) => {
                const k = ymd(d);
                const due = phones.map((p) => roundFor(p, k).pending).filter((n) => n > 0);
                const total = due.reduce((a, b) => a + b, 0);
                return (
                  <th key={k} className={k === today ? "today" : ""}>
                    <div>{d.toLocaleDateString([], { weekday: "short" })} <span className="dim">{d.getDate()}</span></div>
                    {total > 0 && (
                      <button className="btn sm run-day" style={{ fontWeight: 500 }} disabled={!!busyAll}
                        title={`Run this day's next round on every phone that has something to post: ${due.length} phone${due.length === 1 ? "" : "s"}, ${total} action${total === 1 ? "" : "s"}. The same as pressing each phone's Run day.`}
                        onClick={() => runAll(k)}>{busyAll === k ? "Starting…" : `▶ Run all (${total})`}</button>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {(devices || []).map((dev) => (
              <DeviceRows key={dev.id} device={dev} days={days} today={today} byCell={byCell} onPick={(account, date) => setSel({ account, device: dev, date })} onFill={(account) => setFill({ account, device: dev })} startFor={startFor} setStart={setStart} runDay={runDay} autoStart={autoStart} />
            ))}
          </tbody>
        </table>
        {devices && devices.length === 0 && <div className="empty">No phones yet.</div>}
      </div>

      {fill && (
        <AccountFill
          key={fill.account.id}
          account={fill.account}
          device={fill.device}
          weekStart={weekStart}
          next={nextOf(fill.account)}
          startAt={fill.at}
          onSwitch={(account, device, at) => setFill({ account, device, at })}
          onClose={() => setFill(null)}
          onSaved={reload}
        />
      )}
      {sel && (
        <PlanDrawer
          account={sel.account}
          device={sel.device}
          date={sel.date}
          jobs={byCell.get(`${sel.account.id}:${sel.date}`) || []}
          onClose={() => setSel(null)}
          onSaved={reload}
        />
      )}
    </div>
  );
}

const kindOf = (a: string) => (a === "ig_trial" ? "trial" : a.endsWith("_story") ? "story" : "reel");
/** The next round of a day's unposted jobs: the first of each kind per account (queue order). */
function roundOf(jobs: Job[]): Job[] {
  const seen = new Set<string>();
  const out: Job[] = [];
  for (const j of [...jobs].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id)) {
    const k = `${j.account_id}:${kindOf(j.action)}`;
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(j);
  }
  return out;
}

function DeviceRows({ device, days, today, byCell, onPick, onFill, startFor, setStart, runDay, autoStart }: {
  device: Device; days: Date[]; today: string; byCell: Map<string, Job[]>;
  onPick: (a: Account, date: string) => void;
  onFill: (a: Account) => void;
  startFor: (deviceId: string, day: string) => string;
  setStart: (deviceId: string, day: string, value: string) => Promise<void>;
  runDay: (device: Device, day: string, count: number, later: number) => Promise<void>;
  autoStart: boolean;
}) {
  const accounts = device.accounts.filter((a) => a.status !== "banned");
  return (
    <>
      <tr className="dev-row">
        <td>
          <span className="row"><StatusDot connected={device.connected} busy={device.busy} /> {device.name}
            <span className="meta">{device.paused ? "paused" : autoStart ? `default ${fmtHHMM(device.routine_start)}` : "manual start"}</span>
          </span>
        </td>
        {days.map((d) => {
          const k = ymd(d);
          const v = startFor(device.id, k);
          const cellJobs = accounts.flatMap((a) => (byCell.get(`${a.id}:${k}`) || []).filter((j) => j.status !== "done" && j.status !== "running"));
          // one round per press: the first unposted of each kind per account; the rest wait
          const round = roundOf(cellJobs);
          const pending = round.filter((j) => !j.locked).length;
          const later = cellJobs.length - round.length;
          const lockedJobs = round.filter((j) => j.locked);
          return (
            <td key={k} className="start-cell">
              {autoStart && (
                <select className={`start-select ${v ? "set" : ""}`} value={v} title="When this phone's queue starts on this day. Jobs run down the column, one account after another." onChange={(e) => setStart(device.id, k, e.target.value)}>
                  <option value="">{fmtHHMM(device.routine_start)} (default)</option>
                  {TIME_SLOTS.map(([hhmm, label]) => <option key={hhmm} value={hhmm}>{label}</option>)}
                </select>
              )}
              {pending > 0 && device.kind !== "sim" && (
                <button className="btn sm run-day" title={later ? `Run the next round on this phone now: one reel, one trial and the story per account. ${later} more wait for the next press.` : "Run this day's queue on this phone now, in order"} onClick={() => runDay(device, k, pending, later)}>▶ Run day ({pending}{later ? ` +${later}` : ""})</button>
              )}
              {lockedJobs.length > 0 && <span className="small locked-note" title={lockedJobs.map((j) => j.locked).join("\n")}>🔒 {lockedJobs.length} locked</span>}
            </td>
          );
        })}
      </tr>
      {accounts.map((a) => (
        <tr key={a.id}>
          <td>
            <div className={`acct-cell ${a.status === "active" ? "clickable" : ""}`} title="Fill this account's coming days: pick clips in order, captions inline" onClick={() => a.status === "active" && onFill(a)}>
              <PlatformIcon platform={a.platform} />
              <span className="h">@{a.handle}</span>
              {a.status === "paused" && <Pill kind="paused">paused</Pill>}
              {a.status === "active" && <span className="fill-hint">fill ›</span>}
            </div>
          </td>
          {days.map((d) => {
            const k = ymd(d);
            const cellJobs = byCell.get(`${a.id}:${k}`) || [];
            return (
              <td key={k}>
                <div className={`cell ${k === today ? "today" : k < today ? "past" : ""}`} onClick={() => onPick(a, k)}>
                  {cellJobs.map((j) => (
                    <div key={j.id} className={`chip ${j.status} ${j.dry_run_at && j.status === "scheduled" ? "dry" : ""} ${j.locked ? "locked" : ""} ${j.media ? (!inJobAlbum(j.media, device, a.platform) && j.status !== "done" ? "noalbum" : "") : "missing"}`} title={`${actionMeta(j.action).label} · ${j.status}${j.locked ? ` · ${j.locked}` : ""}${j.media && !inJobAlbum(j.media, device, a.platform) && j.status !== "done" ? ` · not in ${jobAlbum(device, a.platform) || "the album"} yet: add it in Photos before it runs` : ""}${j.last_error ? ` · ${j.last_error}` : ""}${j.dry_run_at && j.status === "scheduled" ? ` · dry run passed ${new Date(j.dry_run_at).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}, nothing posted` : ""}`}>
                      {j.locked && <span className="lock" title={j.locked}>🔒</span>}
                      {j.dry_run_at && j.status === "scheduled" && <span className="dry-tag">dry ✓</span>}
                      {j.media && thumbUrl(j.media) ? <img className="th" src={thumbUrl(j.media)} alt="" /> : <span className="th" />}
                      <span className="t">{actionMeta(j.action).label}{j.group_origin_account_id !== null ? (j.group_origin_account_id === a.id ? " · all accounts" : " · ↳") : ""}{j.link_text ? ` · ${j.link_text}` : j.caption ? ` · ${j.caption.slice(0, 30)}` : ""}</span>
                    </div>
                  ))}
                  {cellJobs.length === 0 && <span className="add">+</span>}
                </div>
              </td>
            );
          })}
        </tr>
      ))}
      {accounts.length === 0 && <tr><td colSpan={8} className="dim small" style={{ padding: 10 }}>No active accounts on this phone.</td></tr>}
    </>
  );
}

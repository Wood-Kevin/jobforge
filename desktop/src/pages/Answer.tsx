// Answer a question in place, on "Needs your input" and the job page, instead of going to Profile (Kevin,
// 2026-10-24). An experience question opens an empty item form under the posting's requirement: you
// describe what you did in your own words. It is never prefilled with the posting's sentence, which would
// put the employer's wording in your profile (item 55 began as "experience with AI tools" and was matched
// to requirements it did not show). An eligibility question opens that fact's typed form, or offers to
// confirm the fact you already declared. Saving adds a not-confirmed item; Confirm is your own click.
// "I don't have this" (Kevin, 2026-10-29: "no option to dismiss a question ... if I don't have the skill") saves
// the posting's line; JobForge then counts that line as a gap on every job that has it, the same words only
// (migration 0012, E4 m2-v3). Undone from Profile, "Lines you said you don't have".
// A line the model read as an eligibility condition but the code did not type (`unrecognized`) is not an
// experience question (Company N, 2026-10-24): it offers the fact form instead (residency, hours and
// availability, travel...; guessed from the wording, changeable) and says the job updates only once the
// reading fix (cases E1-E2) is approved.
// Confirm it says so when it worked, and a saved item that is already confirmed (saving a fact again
// without changing it keeps its confirmation) never shows "not confirmed" (Kevin, 2026-11-05: "confirm it
// button not working"; it was working, the box just never said so).
import { useState } from "react";
import { api, type Item, type Schema } from "../api";
import { factSummary } from "../facts";
import { plain } from "../labels";
import { ErrorBox, useAction } from "../ui";
import { FactForm, ItemForm } from "./Profile";

const KINDS: [string, string][] = [["skill", "Skill"], ["role", "Job or role"], ["achievement", "Achievement"], ["cert", "Certification"],
  ["education", "Education"]];

export type Question = { kind: string; type?: string; requirement_id?: number; question: string; unrecognized?: string | null };

const CONDITION: Record<string, string> = {
  work_authorization: "where or when you can work", residency: "where you live", travel: "travel", physical: "a physical requirement",
  sponsorship: "visa sponsorship", license: "a license", clearance: "a security clearance", program_status: "a program status",
  availability: "your hours and availability",
};

// Which fact a misread line is most likely about. The model's own type is often wrong for these (Company N's
// location lines were typed work_authorization), so the wording decides first.
const HOURS = /on-?call|weekends?|holidays?|\bshifts?\b|shift work|24\s*[x/]\s*7|overnight|business hours|working hours|\b\d{1,2}\s*(a|p)\.?m?\.?\s*[-–]/i;
const PLACE = /located|based in|resid|time ?zone|\b(eastern|central|mountain|pacific)\b|remote in/i;
export function guessFactType(quote: string, modelType: string): string {
  if (HOURS.test(quote)) return "availability";
  if (PLACE.test(quote)) return "residency";
  return modelType;
}

export function Answer({ q, schema, items }: { q: Question; schema: Schema | null; items: Item[] }) {
  const act = useAction();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("skill");
  const [saved, setSaved] = useState<number | null>(null);
  const [lacked, setLacked] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const onSaved = (id: number, stillOk: boolean) => { setOpen(false); if (stillOk) setConfirmed(true); else setSaved(id); };
  const fact = q.kind === "eligibility" && q.type ? items.find((i) => i.kind === "eligibility" && i.attributes.type === q.type) : undefined;
  const fields = q.kind === "eligibility" && q.type ? schema?.eligibility[q.type] : undefined;
  const confirm = (id: number) => act.run(async () => { await api.verifyItem(id, null); setSaved(null); setOpen(false); setConfirmed(true); });

  if (q.kind !== "experience" && q.kind !== "eligibility") return null; // a reading conflict has nothing to answer
  if (q.kind === "experience" && q.unrecognized) return <Misread q={q} schema={schema} items={items} />;
  if (confirmed) return <div className="answer"><span>Confirmed. JobForge re-checks your jobs with it; this page updates
    when that's done.</span></div>;
  if (saved !== null) return (
    <div className="answer"><span>Added to your profile (not confirmed). JobForge re-checks your jobs with it; this page
      updates when that's done.</span> <button className="small primary" disabled={act.busy} onClick={() => confirm(saved)}>Confirm it</button>
      <ErrorBox error={act.error} /></div>);
  // A declared but unconfirmed fact only needs your confirmation.
  if (fact && fact.status !== "verified" && !open) return (
    <div className="answer"><span className="muted">You said: {factSummary(fact.attributes.type as string, fact.attributes)}.</span>{" "}
      <button className="small primary" disabled={act.busy} onClick={() => confirm(fact.id)}>Confirm it</button>{" "}
      <button className="small" onClick={() => setOpen(true)}>Change it</button><ErrorBox error={act.error} /></div>);
  if (lacked) return <div className="answer"><span className="muted">Saved: JobForge counts this as something you don't have, here and on
    any job with the same line. This page updates when it's done. (Undo it in your profile.)</span></div>;
  if (!open) return (<>
    <button className="small" onClick={() => setOpen(true)}>Answer here</button>
    {q.kind === "experience" && q.requirement_id !== undefined && <>{" "}
      <button className="small" disabled={act.busy} title="Counts this line as a gap on this job and any job with the same line"
        onClick={() => act.run(async () => { await api.lackRequirement(q.requirement_id!); setLacked(true); })}>I don't have this</button>
      <ErrorBox error={act.error} /></>}</>);
  return (
    <div className="answer form">
      {q.kind === "experience" ? (<>
        <label>Add as{" "}<select value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS.map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <ItemForm key={kind} kind={kind} onSaved={onSaved} onCancel={() => setOpen(false)}
          placeholder="What you actually did that covers this, in your own words (not the posting's)" />
      </>) : fields ? (
        <FactForm type={q.type!} fields={fields} item={fact} onSaved={onSaved} onCancel={() => setOpen(false)} />
      ) : <p className="muted">Loading the form...</p>}
    </div>);
}

// A misread eligibility line: record the fact it asks about (not experience). JobForge checks this line
// against the fact only after the reading fix is approved, so the job does not change yet; the fact is
// ready for it and for every other posting. Confirm stays your own click on the fact.
function Misread({ q, schema, items }: { q: Question; schema: Schema | null; items: Item[] }) {
  const act = useAction();
  const [type, setType] = useState(() => guessFactType(q.question, q.unrecognized!));
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState<number | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const fact = items.find((i) => i.kind === "eligibility" && i.attributes.type === type);
  const fields = schema?.eligibility[type];
  const later = "This job won't change until JobForge reads lines like this one as facts (a fix waiting for your approval).";
  if (saved !== null) return (
    <div className="answer"><span className="muted">Saved to your facts (not confirmed). {later}</span>{" "}
      <button className="small primary" disabled={act.busy}
        onClick={() => act.run(async () => { await api.verifyItem(saved, null); setSaved(null); setConfirmed(true); })}>
        Confirm it</button><ErrorBox error={act.error} /></div>);
  return (
    <div className="answer">
      <span className="muted">This is about {CONDITION[type] ?? "eligibility"}, not experience. Answer it as a fact: </span>
      <select value={type} onChange={(e) => { setType(e.target.value); setOpen(false); }}>
        {Object.keys(schema?.eligibility ?? { [type]: {} }).map((t) => <option key={t} value={t}>{plain(t)}</option>)}</select>{" "}
      {!open && <button className="small" onClick={() => { setOpen(true); setSaved(null); setConfirmed(false); }}>{fact ? "Update it" : "Add it"}</button>}
      {fact && !open && <span className="muted"> You said: {factSummary(type, fact.attributes)}{fact.status === "verified" ? " (confirmed)" : " (not confirmed)"}</span>}
      {confirmed && !open && <span> Confirmed.</span>}
      {open && fields && <div className="form"><FactForm key={type} type={type} fields={fields} item={fact}
        onSaved={(id, stillOk) => { setOpen(false); if (stillOk) setConfirmed(true); else setSaved(id); }}
        onCancel={() => setOpen(false)} /></div>}
      <div className="muted">{later}</div>
    </div>);
}

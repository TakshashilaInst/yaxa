"use client";

/**
 * Brief steps, for faculty: the task for each of the eight steps students follow in their own policy brief,
 * and the self-check they rate themselves on. Two frameworks: Bardach's eightfold path (APP, DFA) and
 * Takshashila's framework for governing emerging technologies, CT23 (TP). One step opens each week from
 * cohort week 3 to week 10. Tasks are programme-level: approve once and they serve every cohort.
 * Yaxa drafts from the framework's guidance; faculty edit and approve. Faculty never see students' briefs.
 */
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { FullPageMessage, LearnHeader, Thinking, useMe } from "@/features/yaxa/common";
import { yaxa, type StepAdmin, type StepFramework } from "@/lib/yaxa-api";

const STATUS: Record<StepAdmin["status"], string> = { none: "No task", draft: "Draft", approved: "Live" };

const words = (t: string) => t.trim().split(/\s+/).filter(Boolean).length;

/** ?framework=ct23&step=3 opens that step (links from Prepare next week). */
function linked(): { framework: string; step: number } {
  if (typeof window === "undefined") return { framework: "", step: 0 };
  const q = new URLSearchParams(window.location.search);
  return { framework: q.get("framework") || "", step: Number(q.get("step")) || 0 };
}

export default function FacultyStepsPage() {
  const { me, error: meError } = useMe();
  const privileged = !!me && (me.is_admin || me.role === "faculty");
  const [frameworks, setFrameworks] = useState<StepFramework[]>([]);
  const [fw, setFw] = useState("");
  const [step, setStep] = useState<number | null>(null);
  const [c, setC] = useState<StepAdmin | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e));
  const reload = () => yaxa.stepAdminList().then(setFrameworks).catch(fail);

  useEffect(() => {
    if (!privileged) return;
    yaxa.stepAdminList().then((f) => { setFrameworks(f); setFw((x) => x || linked().framework || f[0]?.key || ""); }).catch(fail);
  }, [privileged]);

  const linkedOpened = useRef(false);
  useEffect(() => {
    const t = linked();
    if (linkedOpened.current || !t.step || !frameworks.length || fw !== (t.framework || frameworks[0].key)) return;
    linkedOpened.current = true;
    void open(t.step);
  });

  const open = async (n: number) => {
    if (dirty && !window.confirm("Discard your unsaved edits?")) return;
    setStep(n); setC(null); setDirty(false); setError(null); setNote(null);
    try { setC(await yaxa.stepAdminGet(fw, n)); } catch (e) { fail(e); }
  };
  const pick = (key: string) => {
    if (dirty && !window.confirm("Discard your unsaved edits?")) return;
    setFw(key); setStep(null); setC(null); setDirty(false);
  };

  const act = async (label: string, fn: () => Promise<StepAdmin>, done?: string) => {
    setBusy(label); setError(null); setNote(null);
    try {
      setC(await fn());
      setDirty(false);
      if (done) setNote(done);
      void reload();
    } catch (e) { fail(e); }
    setBusy(null);
  };

  const edit = (patch: Partial<StepAdmin>) => { if (c) { setC({ ...c, ...patch }); setDirty(true); } };

  if (meError) return <div className="yx"><FullPageMessage><p className="yx-error">{meError}</p></FullPageMessage></div>;
  if (!me) return <div className="yx"><FullPageMessage><p className="yx-muted">Loading…</p></FullPageMessage></div>;
  if (!privileged) return <div className="yx"><FullPageMessage><p>Brief steps are for faculty. <Link href="/learn">Back</Link></p></FullPageMessage></div>;

  const f = frameworks.find((x) => x.key === fw);
  const hasTask = !!c && c.status !== "none";
  return (
    <div className="yx">
      <LearnHeader me={me} center={<span className="yx-header-title">Brief steps</span>} />
      <main className="yx-page">
        <p style={{ margin: "0 0 12px" }}><Link href="/learn/faculty">← Cohort brief</Link></p>
        <h1 style={{ margin: "4px 0 6px" }}>The eight steps of the policy brief</h1>
        <p className="yx-lede" style={{ marginTop: 0 }}>
          Each student writes one policy brief on a problem of their own, following a framework rather than the session sequence:
          they name the problem in week 2, then one step opens each Sunday from week 3 to week 10. Approve each step&apos;s task once;
          it serves every cohort. Yaxa drafts the task and a short self-check from the framework; edit and approve them here.
          Students&apos; briefs stay private: you see only anonymised patterns in the Friday brief.
        </p>
        <div className="yx-tools" style={{ margin: "12px 0 16px" }}>
          <select value={fw} onChange={(e) => pick(e.target.value)} aria-label="Framework">
            {frameworks.map((x) => <option key={x.key} value={x.key}>{x.title} ({x.tracks.join(", ")})</option>)}
          </select>
        </div>
        {f?.source && <p className="yx-muted" style={{ margin: "0 0 12px", fontSize: 14 }}>Source: {f.source}</p>}
        {error && <p className="yx-error">{error}</p>}
        {note && <p className="yx-muted">{note}</p>}

        <table className="yx-table yx-stack" style={{ marginBottom: 20 }}>
          <thead><tr><th>Step</th><th>Opens</th><th>Status</th><th /></tr></thead>
          <tbody>
            {(f?.steps ?? []).map((r) => (
              <tr key={r.step} style={r.step === step ? { background: "var(--yx-soft, #f5f5f0)" } : undefined}>
                <td><span className="yx-unit-id">{r.step}</span> {r.title}</td>
                <td className="yx-muted" style={{ fontSize: 14 }}>Week {r.step + 2}</td>
                <td>{STATUS[r.status]}</td>
                <td><button className="yx-btn yx-btn-sm yx-btn-ghost" onClick={() => void open(r.step)}>{r.status === "none" ? "Create" : "Open"}</button></td>
              </tr>
            ))}
          </tbody>
        </table>

        {step && !c && !error && <Thinking socratic={false} />}
        {step && c && (
          <section>
            <h2 style={{ fontSize: 20 }}>Step {c.step} · {c.title} <span className="yx-muted" style={{ fontSize: 15 }}>({STATUS[c.status]})</span></h2>
            <p style={{ marginTop: 0 }}><b>Key question:</b> {c.key_question}</p>
            <details className="yx-fold" style={{ marginBottom: 10 }}>
              <summary>What Yaxa works from (the framework&apos;s guidance for this step)</summary>
              <p className="yx-muted" style={{ whiteSpace: "pre-line", fontSize: 14 }}>{c.guidance}</p>
            </details>
            <div className="yx-study-modes" style={{ margin: "8px 0 14px" }}>
              <button className="yx-btn yx-btn-sm yx-btn-ghost" disabled={!!busy}
                onClick={() => {
                  if (hasTask && !window.confirm("Replace this task with a new draft? It will need approving again.")) return;
                  void act("draft", () => yaxa.stepDraft(fw, c.step), "New draft written. Edit it, then approve.");
                }}>
                {busy === "draft" ? "Drafting…" : hasTask ? "Draft again" : "Draft the task"}
              </button>
              {hasTask && (
                <>
                  <button className="yx-btn yx-btn-sm" disabled={!!busy || !dirty}
                    onClick={() => void act("save", () => yaxa.stepSave(fw, c.step, c.prompt, c.self_check), "Saved.")}>
                    {busy === "save" ? "Saving…" : "Save edits"}
                  </button>
                  {c.status !== "approved" ? (
                    <button className="yx-btn yx-btn-sm yx-btn-primary" disabled={!!busy || dirty} title={dirty ? "Save your edits first" : ""}
                      onClick={() => void act("approve", () => yaxa.stepApprove(fw, c.step), "Approved: students see this step once its week opens.")}>
                      Approve
                    </button>
                  ) : (
                    <button className="yx-btn yx-btn-sm yx-btn-ghost" disabled={!!busy}
                      onClick={() => void act("unpublish", () => yaxa.stepUnpublish(fw, c.step), "Hidden from students.")}>
                      Hide from students
                    </button>
                  )}
                </>
              )}
            </div>
            {busy === "draft" && <Thinking socratic={false} />}
            {hasTask && (
              <div className="yx-card">
                <label className="yx-eyebrow" style={{ display: "block" }}>
                  The step task <span className="yx-muted">({words(c.prompt)} words; addressed to the student, works for any problem in the track)</span>
                </label>
                <textarea value={c.prompt} rows={4} style={{ width: "100%" }} onChange={(e) => edit({ prompt: e.target.value })} />
                <label className="yx-eyebrow" style={{ marginTop: 10, display: "block" }}>
                  Self-check <span className="yx-muted">(3–5 statements students rate themselves on; only they see their ratings)</span>
                </label>
                {c.self_check.map((g, i) => (
                  <div key={i} style={{ display: "flex", gap: 6, marginTop: 4 }}>
                    <input value={g} style={{ flex: 1 }} onChange={(e) => edit({ self_check: c.self_check.map((x, j) => (j === i ? e.target.value : x)) })} />
                    <button className="yx-btn yx-btn-sm yx-btn-ghost" title="Remove" onClick={() => edit({ self_check: c.self_check.filter((_, j) => j !== i) })}>✕</button>
                  </div>
                ))}
                {c.self_check.length < 5 && (
                  <button className="yx-btn yx-btn-sm yx-btn-ghost" style={{ marginTop: 6 }} onClick={() => edit({ self_check: [...c.self_check, ""] })}>+ Add a statement</button>
                )}
              </div>
            )}
          </section>
        )}
      </main>
    </div>
  );
}

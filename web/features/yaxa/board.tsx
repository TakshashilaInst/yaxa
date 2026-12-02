"use client";

/**
 * Shared pieces of the cohort board (a Hacker News-style board per cohort): the post row used on the
 * board, on Home and on a post's page, the category and track badges, the upvote control, and the staff
 * cohort picker. Upvotes show only a count; who voted is never shown (the API never returns it).
 */
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { yaxa, type BoardCategory, type BoardPost, type CohortRow, type Me } from "@/lib/yaxa-api";

export const BOARD_EDIT_MS = 15 * 60 * 1000; // authors may edit or delete for 15 minutes (EDIT_WINDOW)
export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** "just now", "12 min ago", "3 hours ago", "2 days ago", then the date. */
export function age(iso: string, now = Date.now()): string {
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  const h = Math.floor(s / 3600);
  if (h < 24) return `${h} ${h === 1 ? "hour" : "hours"} ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} ${d === 1 ? "day" : "days"} ago`;
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
}

/** Track code to its name, from the programmes the viewer can see; falls back to the code. */
export function trackNames(me: Me | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const p of me?.enrolments ?? []) for (const t of p.tracks) out[t.code] = t.name;
  return out;
}

export const isStaff = (me: Me | null) => !!me && (me.is_admin || me.role === "faculty");

/** Link to a post's page; staff carry the cohort they picked so the post resolves in the right board. */
export function postHref(id: string, cohort?: string) {
  return `/learn/board/${encodeURIComponent(id)}${cohort ? `?cohort=${encodeURIComponent(cohort)}` : ""}`;
}

/**
 * Which cohort's board to open. A learner always gets their own (no parameter is sent). Staff aren't
 * members of a cohort: they take ?cohort= or the first cohort in the list, and can switch with the picker.
 */
export function useBoardCohort(me: Me | null) {
  const params = useSearchParams();
  const staff = isStaff(me);
  const [cohorts, setCohorts] = useState<CohortRow[]>([]);
  const [picked, setPicked] = useState<string | undefined>(params.get("cohort") || undefined);
  const [listed, setListed] = useState(false); // staff: the cohort list has come back (it may be empty)
  const [listError, setListError] = useState<string | null>(null);
  useEffect(() => {
    if (!staff) return;
    yaxa.cohorts().then((c) => { setCohorts(c); setPicked((x) => x || c[0]?.code); })
      .catch((e) => setListError(`Couldn't load the cohorts: ${errText(e)}`)).finally(() => setListed(true));
  }, [staff]);
  // `none`: staff and there is no cohort to open, so pages say so instead of loading forever.
  // `listError` says why when the list failed to load, rather than claiming there are no cohorts.
  const none = staff && listed && !picked;
  return { staff, cohorts, cohort: staff ? picked : undefined, setCohort: setPicked, ready: !!me && (!staff || !!picked), none, listError };
}

export function CohortPicker({ cohorts, value, onChange }: { cohorts: CohortRow[]; value?: string; onChange: (code: string) => void }) {
  if (cohorts.length < 2) return null;
  return (
    <label className="yx-meta yx-board-picker">
      Cohort
      <select value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
        {cohorts.map((c) => <option key={c.code} value={c.code}>{c.code}</option>)}
      </select>
    </label>
  );
}

export function CategoryBadge({ code, categories }: { code: string; categories: BoardCategory[] }) {
  const label = categories.find((c) => c.code === code)?.label ?? code;
  return <span className={`yx-board-cat is-${code}`}>{label}</span>;
}

export function TrackBadge({ track, names }: { track: string | null; names: Record<string, string> }) {
  if (!track) return null;
  return <span className="yx-board-track">{names[track] ?? track}</span>;
}

/** Author, staff badge, track and the opt-in profile line, as one wrapping line. */
export function Byline({ author, staff, track, profileLine, names }: {
  author: string; staff: boolean; track: string | null; profileLine: string; names: Record<string, string>;
}) {
  return (
    <>
      <b className="yx-board-author">{author}</b>
      {staff && <span className="yx-disc-staff">Faculty</span>}
      {track && <> · <TrackBadge track={track} names={names} /></>}
      {profileLine && <span className="yx-board-profile"> · {profileLine}</span>}
    </>
  );
}

/**
 * ▲ and the count. A button when the viewer can vote; just the count on their own post, on a closed
 * board, or where voting isn't offered (Home).
 */
export function VoteControl({ post, onVote, disabled }: { post: BoardPost; onVote?: () => Promise<unknown> | void; disabled?: boolean }) {
  const [sending, setSending] = useState(false);
  if (!onVote || post.mine || disabled) {
    return (
      <span className="yx-board-vote is-static" title={post.mine ? "Your post" : undefined}
        aria-label={`${post.votes} ${post.votes === 1 ? "upvote" : "upvotes"}`}>
        <span aria-hidden>▲</span><span>{post.votes}</span>
      </span>
    );
  }
  return (
    <button type="button" className={`yx-board-vote${post.i_voted ? " is-on" : ""}`} disabled={sending}
      onClick={() => {
        // one vote at a time: a quick double-click would otherwise send an upvote and its undo
        if (sending) return;
        setSending(true);
        Promise.resolve(onVote()).catch(() => {}).finally(() => setSending(false));
      }}
      aria-pressed={post.i_voted} aria-label={post.i_voted ? `Remove your upvote (${post.votes})` : `Upvote (${post.votes})`}>
      <span aria-hidden>▲</span><span>{post.votes}</span>
    </button>
  );
}

const commentsLabel = (n: number) => (n ? `${n} ${n === 1 ? "comment" : "comments"}` : "No comments yet");

/** One post in a list: ▲ count, category, title, then author · track · profile line · age · comments. */
export function PostRow({ post, categories, names, cohort, onVote, closed, now }: {
  post: BoardPost; categories: BoardCategory[]; names: Record<string, string>;
  cohort?: string; onVote?: () => Promise<unknown> | void; closed?: boolean; now?: number;
}) {
  const href = postHref(post.id, cohort);
  return (
    <li className={`yx-board-row${post.pinned ? " is-pinned" : ""}`}>
      <VoteControl post={post} onVote={onVote} disabled={closed} />
      <div className="yx-board-main">
        <div className="yx-board-titleline">
          {post.pinned && <span className="yx-board-pin">Pinned</span>}
          <CategoryBadge code={post.category} categories={categories} />
          <Link href={href} className="yx-board-title">{post.title}</Link>
        </div>
        <div className="yx-board-meta">
          <Byline author={post.author} staff={post.staff} track={post.track} profileLine={post.profile_line} names={names} />
          {" · "}{age(post.created_at, now)}{post.edited ? " · edited" : ""}
          {" · "}<Link href={href}>{commentsLabel(post.comments)}</Link>
        </div>
      </div>
    </li>
  );
}

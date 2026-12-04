"use client";

/**
 * One post on the cohort board and its thread. Comments go two levels deep: a comment, and replies to it
 * (no replies to replies). Authors can edit or delete for 15 minutes; after that a post can still be
 * deleted while nobody has commented. Faculty and staff can pin (at most 2) and hide anything.
 */
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { Crumbs, FullPageMessage, LearnHeader, useMe } from "@/features/yaxa/common";
import { BOARD_EDIT_MS, Byline, CategoryBadge, CohortPicker, VoteControl, age, errText, trackNames, useBoardCohort } from "@/features/yaxa/board";
import { LinkedText } from "@/features/yaxa/linkify";
import { yaxa, type BoardCategory, type BoardComment, type BoardPostDetail } from "@/lib/yaxa-api";

const MAX_TITLE = 120;
const MAX_BODY = 3000;
const MAX_COMMENT = 2000;

function Composer({ label, placeholder, onSend, onCancel, initial = "" }: {
  label: string; placeholder: string; onSend: (text: string) => Promise<void>; onCancel?: () => void; initial?: string;
}) {
  const [text, setText] = useState(initial);
  const [busy, setBusy] = useState(false);
  return (
    <div className="yx-disc-compose yx-board-compose">
      <textarea rows={3} value={text} maxLength={MAX_COMMENT} placeholder={placeholder} aria-label={placeholder} autoFocus={!!initial}
        onChange={(e) => setText(e.target.value)} />
      <div className="yx-board-actions">
        <button type="button" className="yx-btn yx-btn-primary yx-btn-sm" disabled={busy || !text.trim()}
          onClick={async () => {
            setBusy(true);
            try { await onSend(text.trim()); setText(""); } catch { /* the page shows the error */ }
            setBusy(false);
          }}>
          {busy ? "Sending…" : label}
        </button>
        {onCancel && <button type="button" className="yx-linklike" onClick={onCancel}>Cancel</button>}
      </div>
    </div>
  );
}

/** Every comment's replies, oldest first, keyed by the comment's id ("" for top-level comments). */
type Kids = Record<string, BoardComment[]>;
const countUnder = (id: string, kids: Kids): number =>
  (kids[id] ?? []).reduce((n, r) => n + 1 + countUnder(r.id, kids), 0);

/** Deeper than this, replies stop moving right, so a long exchange stays readable on a phone. */
const MAX_INDENT = 6;

/** One comment and, under it, its replies at any depth, like Hacker News. [–] folds a comment and everything under it. */
function Comment({ c, kids, depth, pid, cohort, staff, closed, names, now, onChange, onError }: {
  c: BoardComment; kids: Kids; depth: number; pid: string; cohort?: string; staff: boolean; closed: boolean;
  names: Record<string, string>; now: number; onChange: () => void; onError: (e: string) => void;
}) {
  const [mode, setMode] = useState<"" | "edit" | "reply">("");
  const [folded, setFolded] = useState(false);
  const replies = kids[c.id] ?? [];
  // a closed cohort's board is read-only: no replies or author edits; staff can still hide
  const fresh = !closed && now - new Date(c.created_at).getTime() < BOARD_EDIT_MS;
  const run = (p: Promise<unknown>) => p.then(() => { setMode(""); onChange(); }).catch((e) => { onError(errText(e)); throw e; });
  const under = folded ? countUnder(c.id, kids) : 0;
  return (
    <li id={`c-${c.id}`} className={`yx-board-comment${folded ? " is-folded" : ""}`}>
      <div className="yx-board-meta">
        <Byline author={c.author} staff={c.staff} track={c.track} profileLine={c.profile_line} names={names} />
        {" · "}{age(c.created_at, now)}{c.edited ? " · edited" : ""}
        {c.parent && <>{" · "}<a href={`#c-${c.parent}`}>parent</a></>}
        {" "}
        <button type="button" className="yx-linklike yx-board-fold" aria-expanded={!folded}
          aria-label={folded ? "Show this comment and its replies" : "Fold this comment and its replies"}
          onClick={() => setFolded((f) => !f)}>
          {folded ? `[+${under ? ` ${under}` : ""}]` : "[–]"}
        </button>
      </div>
      {!folded && (
        <>
          {mode === "edit" ? (
            <Composer label="Save" placeholder="Edit your comment" initial={c.text} onCancel={() => setMode("")}
              onSend={(t) => run(yaxa.boardEditComment(pid, c.id, t, cohort))} />
          ) : (
            <div className="yx-disc-text"><LinkedText text={c.text} /></div>
          )}
          {mode === "" && (
            <div className="yx-board-actions yx-board-small">
              {!closed && <button type="button" className="yx-linklike" onClick={() => setMode("reply")}>Reply</button>}
              {c.mine && fresh && <button type="button" className="yx-linklike yx-muted" onClick={() => setMode("edit")}>Edit</button>}
              {c.mine && fresh && (
                <button type="button" className="yx-linklike yx-muted"
                  onClick={() => { if (confirm("Delete this comment?")) run(yaxa.boardDeleteComment(pid, c.id, cohort)).catch(() => {}); }}>Delete</button>
              )}
              {staff && !(c.mine && fresh) && (
                <button type="button" className="yx-linklike yx-muted"
                  onClick={() => { if (confirm("Hide this comment and its replies from the cohort?")) run(yaxa.boardDeleteComment(pid, c.id, cohort)).catch(() => {}); }}>Hide</button>
              )}
            </div>
          )}
          {mode === "reply" && (
            <Composer label="Reply" placeholder={`Reply to ${c.author}`} onCancel={() => setMode("")}
              onSend={(t) => run(yaxa.boardComment(pid, t, c.id, cohort))} />
          )}
          {!!replies.length && (
            <ul className={`yx-board-replies${depth + 1 >= MAX_INDENT ? " is-flat" : ""}`}>
              {replies.map((r) => (
                <Comment key={r.id} c={r} kids={kids} depth={depth + 1} pid={pid} cohort={cohort} staff={staff} closed={closed}
                  names={names} now={now} onChange={onChange} onError={onError} />
              ))}
            </ul>
          )}
        </>
      )}
    </li>
  );
}

function EditPost({ post, cohort, onDone, onCancel }: { post: BoardPostDetail; cohort?: string; onDone: () => void; onCancel: () => void }) {
  const [title, setTitle] = useState(post.title);
  const [body, setBody] = useState(post.body);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="yx-board-form">
      <label className="yx-board-field">
        <span className="yx-muted yx-board-small">Title</span>
        <input value={title} maxLength={MAX_TITLE} onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className="yx-board-field">
        <span className="yx-muted yx-board-small">Details (optional)</span>
        <textarea rows={5} value={body} maxLength={MAX_BODY} onChange={(e) => setBody(e.target.value)} />
      </label>
      {error && <p className="yx-error">{error}</p>}
      <div className="yx-board-actions">
        <button type="button" className="yx-btn yx-btn-primary yx-btn-sm" disabled={busy || !title.trim()}
          onClick={async () => {
            setBusy(true); setError(null);
            try { await yaxa.boardEdit(post.id, title.trim(), body, cohort); onDone(); } catch (e) { setError(errText(e)); setBusy(false); }
          }}>
          {busy ? "Saving…" : "Save"}
        </button>
        <button type="button" className="yx-linklike" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

function PostPage() {
  const router = useRouter();
  const { pid } = useParams<{ pid: string }>();
  const { me, error: meError } = useMe();
  const { staff, cohorts, cohort, setCohort, ready, none, listError } = useBoardCohort(me);
  const [cats, setCats] = useState<BoardCategory[]>([]);
  const [post, setPost] = useState<BoardPostDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [now, setNow] = useState(0);
  const names = trackNames(me);
  const boardHref = `/learn/board${cohort ? `?cohort=${encodeURIComponent(cohort)}` : ""}`;

  useEffect(() => { yaxa.boardCategories().then(setCats).catch(() => {}); }, []);

  const load = useCallback(() => {
    if (!ready || !pid) return;
    yaxa.boardPost(pid, cohort)
      .then((p) => { setPost(p); setLoadError(null); setNow(Date.now()); })
      .catch((e) => setLoadError(errText(e)));
  }, [ready, pid, cohort]);
  useEffect(load, [load]);

  const act = (p: Promise<unknown>, after: () => void = load) => {
    setError(null);
    return p.then(after).catch((e) => setError(errText(e)));
  };

  if (meError) return <div className="yx"><FullPageMessage><p className="yx-error">{meError}</p></FullPageMessage></div>;
  if (none) {
    return (
      <div className="yx"><FullPageMessage>
        <p>{listError ?? "No cohorts yet."}</p>
        <p><Link href="/learn">Go to my home page</Link></p>
      </FullPageMessage></div>
    );
  }
  if (!me || (!post && !loadError)) return <div className="yx"><FullPageMessage><p className="yx-muted">Loading…</p></FullPageMessage></div>;
  if (!post) {
    return (
      <div className="yx"><FullPageMessage>
        <p>{/no such post/i.test(loadError ?? "") ? "This post isn't on the board any more. Its author or the faculty may have removed it." : loadError}</p>
        {staff && <CohortPicker cohorts={cohorts} value={cohort} onChange={(c) => { setLoadError(null); setCohort(c); }} />}
        <p><Link href={boardHref}>Go to the cohort board</Link></p>
      </FullPageMessage></div>
    );
  }

  // a closed cohort's board is read-only: no voting, commenting or author edits; staff can still hide and pin
  const fresh = !post.closed && now - new Date(post.created_at).getTime() < BOARD_EDIT_MS;
  const canDelete = !post.closed && post.mine && (fresh || post.comments === 0);
  // the thread arrives depth first; group it by parent to draw the tree
  const kids: Kids = {};
  for (const c of post.thread) (kids[c.parent ?? ""] ??= []).push(c);
  const tops = kids[""] ?? [];

  return (
    <div className="yx">
      <LearnHeader me={me} />
      <main className="yx-page yx-board-page">
        <Crumbs items={[{ label: "Cohort board", href: boardHref }, { label: post.title.length > 40 ? `${post.title.slice(0, 39)}…` : post.title }]} />
        <article className="yx-card yx-board-post">
          <div className="yx-board-row is-head">
            <VoteControl post={post} disabled={post.closed} onVote={() => act(yaxa.boardVote(post.id, cohort).then((r) => setPost((p) => p && { ...p, ...r })), () => {})} />
            <div className="yx-board-main">
              <div className="yx-board-titleline">
                {post.pinned && <span className="yx-board-pin">Pinned</span>}
                <CategoryBadge code={post.category} categories={cats} />
              </div>
              {editing ? (
                <EditPost post={post} cohort={cohort} onCancel={() => setEditing(false)} onDone={() => { setEditing(false); load(); }} />
              ) : (
                <>
                  <h1 className="yx-board-post-title">{post.title}</h1>
                  <div className="yx-board-meta">
                    <Byline author={post.author} staff={post.staff} track={post.track} profileLine={post.profile_line} names={names} />
                    {" · "}{age(post.created_at, now)}{post.edited ? " · edited" : ""}
                  </div>
                  {post.body && <div className="yx-disc-text yx-board-body"><LinkedText text={post.body} /></div>}
                  {post.image && (
                    <a href={yaxa.boardImageUrl(post.image, cohort)} target="_blank" rel="noreferrer" className="yx-board-image">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={yaxa.boardImageUrl(post.image, cohort)} alt={`Image posted by ${post.author}`} loading="lazy" />
                    </a>
                  )}
                </>
              )}
            </div>
          </div>
          {!editing && (post.mine || staff) && (
            <div className="yx-board-actions yx-board-small yx-board-tools">
              {post.mine && fresh && <button type="button" className="yx-linklike" onClick={() => setEditing(true)}>Edit</button>}
              {canDelete && (
                <button type="button" className="yx-linklike yx-muted"
                  onClick={() => { if (confirm("Delete this post?")) act(yaxa.boardDelete(post.id, cohort), () => router.push(boardHref)); }}>Delete</button>
              )}
              {staff && (
                <button type="button" className="yx-linklike" onClick={() => act(yaxa.boardPin(post.id, !post.pinned, cohort))}>
                  {post.pinned ? "Unpin" : "Pin"}
                </button>
              )}
              {staff && !canDelete && (
                <button type="button" className="yx-linklike yx-muted"
                  onClick={() => { if (confirm("Hide this post and its comments from the cohort?")) act(yaxa.boardDelete(post.id, cohort), () => router.push(boardHref)); }}>Hide</button>
              )}
            </div>
          )}
        </article>

        {error && <p className="yx-error">{error}</p>}

        <section className="yx-board-thread" aria-label="Comments">
          <h2 className="yx-board-thread-title">
            {post.comments ? `${post.comments} ${post.comments === 1 ? "comment" : "comments"}` : "No comments yet"}
          </h2>
          {post.closed ? (
            <p className="yx-muted">This cohort has finished, so its board is read-only.</p>
          ) : (
            <Composer label="Comment" placeholder="Add a comment" onSend={(t) => {
              setError(null);
              // keep the text in the box if posting fails
              return yaxa.boardComment(post.id, t, null, cohort).then(load).catch((e) => { setError(errText(e)); throw e; });
            }} />
          )}
          {!!tops.length && (
            <ul className="yx-board-comments">
              {tops.map((c) => (
                <Comment key={c.id} c={c} kids={kids} depth={0} pid={post.id} cohort={cohort} staff={staff} closed={post.closed} names={names}
                  now={now} onChange={load} onError={setError} />
              ))}
            </ul>
          )}
        </section>
      </main>
    </div>
  );
}

export default function BoardPostPage() {
  return <Suspense fallback={null}><PostPage /></Suspense>;
}

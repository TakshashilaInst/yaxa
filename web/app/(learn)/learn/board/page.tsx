"use client";

/**
 * The cohort board: one Hacker News-style board per cohort, seen by every track. Posts sit in a category,
 * rank by upvotes and age (Top) or by time (New), and pinned posts come first. A learner always sees their
 * own cohort's board; faculty and staff pick a cohort. ?new=1 opens the post form (Home's Post button).
 */
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import { Crumbs, FullPageMessage, LearnHeader, useMe } from "@/features/yaxa/common";
import { CohortPicker, PostRow, errText, postHref, trackNames, useBoardCohort } from "@/features/yaxa/board";
import { yaxa, type BoardCategory, type BoardList, type BoardMe } from "@/lib/yaxa-api";

const MAX_TITLE = 120;
const MAX_BODY = 3000;

/** Asked once, the first time someone posts: show their profile line next to their posts? */
function ProfileOptIn({ me, onChange }: { me: BoardMe; onChange: (m: BoardMe) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (me.board_asked || !me.line) return null;
  const choose = async (yes: boolean) => {
    setBusy(true); setError(null);
    try { onChange(await yaxa.boardSetMe(yes)); } catch (e) { setError(errText(e)); }
    setBusy(false);
  };
  return (
    <div className="yx-board-optin">
      <p>Show &apos;{me.line}&apos; next to my posts?</p>
      <div className="yx-board-actions">
        <button type="button" className="yx-btn yx-btn-ghost yx-btn-sm" disabled={busy} onClick={() => choose(true)}>Yes</button>
        <button type="button" className="yx-btn yx-btn-ghost yx-btn-sm" disabled={busy} onClick={() => choose(false)}>No thanks</button>
      </div>
      {error && <p className="yx-error">{error}</p>}
    </div>
  );
}

/**
 * The standing choice, so the profile line can be turned on or off at any time, not only when first asked.
 * Hidden when the profile has no field or role, since there would be nothing to show.
 */
function ProfileToggle({ me, onChange }: { me: BoardMe; onChange: (m: BoardMe) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!me.line || !me.board_asked) return null; // until they've answered the one-time offer, that offer is the control
  const set = async (on: boolean) => {
    setBusy(true); setError(null);
    try { onChange(await yaxa.boardSetMe(on)); } catch (e) { setError(errText(e)); }
    setBusy(false);
  };
  return (
    <div className="yx-board-toggle yx-board-small">
      <label className="yx-meta">
        <input type="checkbox" checked={me.board_profile} disabled={busy} onChange={(e) => void set(e.target.checked)} />
        {" "}Show my field and role next to my posts <span className="yx-muted">({me.line})</span>
      </label>
      {error && <p className="yx-error">{error}</p>}
    </div>
  );
}

function PostForm({ categories, cohort, me, onMe, onPosted, onCancel }: {
  categories: BoardCategory[]; cohort?: string; me: BoardMe;
  onMe: (m: BoardMe) => void; onPosted: (id: string) => void; onCancel: () => void;
}) {
  const [category, setCategory] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [image, setImage] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const hint = categories.find((c) => c.code === category)?.hint;

  async function attach(file: File | undefined) {
    if (!file) return;
    setError(null); setUploading(true);
    try { setImage((await yaxa.boardImageUpload(file, cohort)).image); } catch (e) { setError(errText(e)); }
    setUploading(false);
    if (picker.current) picker.current.value = "";
  }

  async function submit() {
    if (!category) { setError("Pick a category for your post."); return; }
    setBusy(true); setError(null);
    try {
      const p = await yaxa.boardCreate({ category, title: title.trim(), body, image: image ?? "" }, cohort);
      // nothing to offer when the profile has no field or role: record the choice so it isn't asked again
      if (!me.board_asked && !me.line) yaxa.boardSetMe(false).then(onMe).catch(() => {});
      onPosted(p.id);
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  }

  return (
    <div className="yx-card yx-board-form">
      <h2 className="yx-board-form-title">New post</h2>
      <fieldset className="yx-board-fieldset">
        <legend className="yx-muted yx-board-small">Category</legend>
        <div className="yx-board-chips">
          {categories.map((c) => (
            <button key={c.code} type="button" aria-pressed={c.code === category}
              className={`yx-chip${c.code === category ? " yx-chip-on" : ""}`} onClick={() => setCategory(c.code)}>
              {c.label}
            </button>
          ))}
        </div>
        {hint && <p className="yx-muted yx-board-hint">{hint}</p>}
      </fieldset>
      <label className="yx-board-field">
        <span className="yx-muted yx-board-small">Title</span>
        <input value={title} maxLength={MAX_TITLE} onChange={(e) => setTitle(e.target.value)} />
        <span className="yx-muted yx-board-count">{title.length}/{MAX_TITLE}</span>
      </label>
      <label className="yx-board-field">
        <span className="yx-muted yx-board-small">Details (optional)</span>
        <textarea rows={5} value={body} maxLength={MAX_BODY} onChange={(e) => setBody(e.target.value)}
          placeholder="Links: [label](https://…)" />
        {body.length > MAX_BODY - 300 && <span className="yx-muted yx-board-count">{body.length}/{MAX_BODY}</span>}
      </label>
      <div className="yx-board-actions">
        <input ref={picker} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={(e) => void attach(e.target.files?.[0])} />
        {image ? (
          <span className="yx-board-attached">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={yaxa.boardImageUrl(image, cohort)} alt="Image to post" />
            <button type="button" className="yx-linklike" onClick={() => setImage(null)}>Remove image</button>
          </span>
        ) : (
          <button type="button" className="yx-btn yx-btn-ghost yx-btn-sm" disabled={uploading} onClick={() => picker.current?.click()}
            title="JPEG, PNG or WebP, up to 5 MB">
            {uploading ? "Uploading…" : "Add an image"}
          </button>
        )}
      </div>
      <ProfileOptIn me={me} onChange={onMe} />
      <p className="yx-muted yx-board-small">Everyone in your cohort, across tracks, and the faculty can read this.</p>
      {error && <p className="yx-error">{error}</p>}
      <div className="yx-board-actions">
        <button type="button" className="yx-btn yx-btn-primary" disabled={busy || uploading || !title.trim()} onClick={submit}>
          {busy ? "Posting…" : "Post"}
        </button>
        <button type="button" className="yx-linklike" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

function Board() {
  const router = useRouter();
  const params = useSearchParams();
  const { me, error: meError } = useMe();
  const { staff, cohorts, cohort, setCohort, ready, none, listError } = useBoardCohort(me);
  const [cats, setCats] = useState<BoardCategory[]>([]);
  const [data, setData] = useState<BoardList | null>(null);
  const [sort, setSort] = useState<"top" | "new">("top");
  const [category, setCategory] = useState("");
  const [myTrack, setMyTrack] = useState(false);
  const [writing, setWriting] = useState(params.get("new") === "1");
  const [error, setError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [now, setNow] = useState(0);

  const track = data ? me?.enrolments.find((p) => p.cohort === data.cohort)?.track ?? null : null;
  const names = trackNames(me);

  useEffect(() => { yaxa.boardCategories().then(setCats).catch(() => {}); }, []);

  // opening the board clears "new posts" on Home, now and again on leaving
  useEffect(() => {
    if (!me) return;
    yaxa.whatsNewSeen("board").catch(() => {});
    return () => { yaxa.whatsNewSeen("board").catch(() => {}); };
  }, [me]);

  const load = useCallback(() => {
    if (!ready) return;
    yaxa.board({ sort, category, track: myTrack && track ? track : "", cohort })
      .then((d) => { setData(d); setLoadError(null); setNow(Date.now()); })
      .catch((e) => setLoadError(errText(e)));
  }, [ready, sort, category, myTrack, track, cohort]);
  useEffect(load, [load]);

  async function vote(id: string) {
    setError(null);
    try {
      const r = await yaxa.boardVote(id, cohort);
      setData((d) => d && { ...d, posts: d.posts.map((p) => (p.id === id ? { ...p, ...r } : p)) });
    } catch (e) { setError(errText(e)); }
  }

  if (meError) return <div className="yx"><FullPageMessage><p className="yx-error">{meError}</p></FullPageMessage></div>;
  if (none) {
    return (
      <div className="yx"><FullPageMessage>
        <p>{listError ?? "No cohorts yet."}</p>
        <p><Link href="/learn">Go to my home page</Link></p>
      </FullPageMessage></div>
    );
  }
  if (!me || (!data && !loadError)) return <div className="yx"><FullPageMessage><p className="yx-muted">Loading…</p></FullPageMessage></div>;
  if (!data) {
    return (
      <div className="yx"><FullPageMessage>
        <p>{!staff && /not in a cohort/i.test(loadError ?? "")
          ? "Join your cohort (from the link in your welcome email) to see your cohort's board."
          : loadError}</p>
        <p><Link href="/learn">Go to my home page</Link></p>
      </FullPageMessage></div>
    );
  }

  const filtered = !!category || myTrack;
  return (
    <div className="yx">
      <LearnHeader me={me} />
      <main className="yx-page yx-board-page">
        <Crumbs items={[{ label: "Cohort board" }]} />
        <div className="yx-board-head">
          <h1>Cohort board<span className="yx-muted yx-board-cohort"> · {data.cohort}</span></h1>
          {!data.closed && !writing && (
            <button type="button" className="yx-btn yx-btn-primary" onClick={() => setWriting(true)}>Post</button>
          )}
        </div>
        {staff && <CohortPicker cohorts={cohorts} value={cohort} onChange={(c) => { setData(null); setCohort(c); }} />}
        <p className="yx-muted yx-board-lede">
          Ask the cohort, share what you found, plan a meetup. For a question about a session&apos;s readings, ask on the session page, where Yaxa and faculty answer.
        </p>
        {data.closed && <p className="yx-muted">{data.cohort} has finished, so its board is read-only.</p>}
        <ProfileToggle me={data.me} onChange={(m) => { setData((d) => d && { ...d, me: m }); load(); }} />

        {writing && !data.closed && (
          <PostForm categories={cats} cohort={cohort} me={data.me}
            onMe={(m) => setData((d) => d && { ...d, me: m })}
            onPosted={(id) => router.push(postHref(id, cohort))}
            onCancel={() => setWriting(false)} />
        )}

        <div className="yx-board-filters">
          <div className="yx-board-chips" role="group" aria-label="Sort">
            {(["top", "new"] as const).map((s) => (
              <button key={s} type="button" aria-pressed={sort === s}
                className={`yx-btn yx-btn-sm ${sort === s ? "yx-btn-primary" : "yx-btn-ghost"}`} onClick={() => setSort(s)}>
                {s === "top" ? "Top" : "New"}
              </button>
            ))}
          </div>
          <div className="yx-board-chips" role="group" aria-label="Show">
            <button type="button" aria-pressed={!category} className={`yx-chip${!category ? " yx-chip-on" : ""}`} onClick={() => setCategory("")}>All</button>
            {cats.map((c) => (
              <button key={c.code} type="button" aria-pressed={category === c.code}
                className={`yx-chip${category === c.code ? " yx-chip-on" : ""}`} onClick={() => setCategory(category === c.code ? "" : c.code)}>
                {c.label}
              </button>
            ))}
            {track && (
              <button type="button" aria-pressed={myTrack} className={`yx-chip${myTrack ? " yx-chip-on" : ""}`} onClick={() => setMyTrack((x) => !x)}>
                My track
              </button>
            )}
          </div>
        </div>

        {error && <p className="yx-error">{error}</p>}
        {loadError && <p className="yx-error">{loadError}</p>}
        {data.posts.length ? (
          <ul className="yx-board-list">
            {data.posts.map((p) => (
              <PostRow key={p.id} post={p} categories={cats} names={names} cohort={cohort} now={now}
                closed={data.closed} onVote={() => vote(p.id)} />
            ))}
          </ul>
        ) : (
          <p className="yx-muted yx-board-empty">
            {filtered ? "Nothing here yet. Try All, or start the first post." : "No posts yet. Ask a question, share a resource, or plan a meetup."}
          </p>
        )}
      </main>
    </div>
  );
}

export default function BoardPage() {
  return <Suspense fallback={null}><Board /></Suspense>;
}

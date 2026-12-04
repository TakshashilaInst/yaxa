"use client";

/**
 * The student's home is "this week". Top to bottom: where they are in the week's rhythm (Learn,
 * Apply = this week's brief step, Check, Saturday), what's new since their last visit, announcements, this week's sessions
 * each with one next step, the cohort board (pinned and top posts, and this week's session questions), "Ways to learn" (every way to study, grouped by what the student wants to do),
 * their modules, and their past conversations folded under "More".
 */
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { FullPageMessage, LearnHeader, useMe } from "@/features/yaxa/common";
import { EnrolPicker } from "@/features/yaxa/enrol";
import { AnnouncementStrip } from "@/features/yaxa/announcements";
import { ThisWeek } from "@/features/yaxa/week";
import { WaysToLearn } from "@/features/yaxa/ways";
import { PostRow, isStaff, trackNames } from "@/features/yaxa/board";
import {
  yaxa,
  type ConversationSummary,
  type ModuleSummary,
  type ModuleView,
  type ProgrammeView,
  type ReviewDue,
  type SimScenarioCard,
  type WeekView,
  type AnnouncementList,
  type WhatsNew,
  type FacultyView,
  type BoardCategory,
  type BoardHome,
  type BoardPost,
  type Me,
} from "@/lib/yaxa-api";

function convHref(c: ConversationSummary) {
  return c.kind === "panel" ? `/learn/panel?id=${c.id}` : `/learn/chat/${c.id}`;
}

function convLabel(c: ConversationSummary) {
  if (c.kind === "panel") return `Faculty panel${c.module ? ` · ${c.module}` : ""}`;
  if (c.kind === "programme") return "Whole programme";
  return [c.module, c.unit].filter(Boolean).join(" · ");
}

// ----------------------------------------------------------- the week's rhythm
const PHASES = [
  { name: "Learn", days: "Sun–Tue" },
  { name: "Apply", days: "Wed–Thu" },
  { name: "Check", days: "any time" },
  { name: "Saturday", days: "live" },
];

/** Which step of the week it is today, in IST (as in the sprint spec): Sun–Tue Learn, Wed–Thu Apply,
 *  Friday the last chance for the Check, Saturday live. */
function phaseToday(): number {
  const day = new Date().toLocaleDateString("en-GB", { weekday: "short", timeZone: "Asia/Kolkata" });
  return ({ Sun: 0, Mon: 0, Tue: 0, Wed: 1, Thu: 1, Fri: 2, Sat: 3 } as Record<string, number>)[day] ?? -1;
}

function WeekRhythm() {
  const now = phaseToday();
  return (
    <div className="yx-rhythm">
      <ol>
        {PHASES.map((p, i) => (
          <li key={p.name} className={i === now ? "is-now" : ""} aria-current={i === now ? "step" : undefined}>
            <span className="yx-rhythm-n">0{i + 1}</span> {p.name} <span className="yx-rhythm-days">{p.days}</span>
          </li>
        ))}
      </ol>
      <Link href="/learn/how-it-works">How a Yaxa week works →</Link>
    </div>
  );
}

function plural(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`;
}

/** One line: new posts and replies on the cohort board, replies to my questions. */
function NewSince({ news }: { news: WhatsNew | null }) {
  const board = (news?.board_posts ?? 0) + (news?.board_replies ?? 0);
  if (!news?.cohort || !(news.discussion || board)) return null;
  const where = news.discussion_where[0];
  const boardText = [
    news.board_posts ? `${plural(news.board_posts, "new post", "new posts")}` : "",
    news.board_replies ? `${plural(news.board_replies, "reply", "replies")} to you` : "",
  ].filter(Boolean).join(" · ");
  return (
    <p className="yx-new">
      <span className="yx-eyebrow">New since your last visit</span>{" "}
      {!!board && (
        <Link href="/learn/board" onClick={() => { yaxa.whatsNewSeen("board").catch(() => {}); }}>{boardText}</Link>
      )}
      {!!board && !!news.discussion && " · "}
      {!!news.discussion && where && (
        <Link href={where.module ? `/learn/module/${encodeURIComponent(where.module)}#${where.session}` : "/learn"}
          onClick={() => { yaxa.whatsNewSeen("discussion").catch(() => {}); }}>
          {plural(news.discussion, "reply", "replies")} to your questions ({news.discussion_where.map((w) => w.session).join(", ")})
        </Link>
      )}
    </p>
  );
}

// ------------------------------------------------------------ cohort board
const sessionHref = (l: { module: string; session: string }) => `/learn/module/${encodeURIComponent(l.module)}#${l.session}`;

/** "3 questions about this week's sessions · 1 waiting for a classmate's answer", each session linked. */
function SessionQuestions({ s }: { s: BoardHome["sessions"] }) {
  if (s.questions <= 0) return null;
  const first = s.links[0];
  const text = `${plural(s.questions, "question", "questions")} about this week's sessions`;
  return (
    <p className="yx-board-sessions">
      {first ? <Link href={sessionHref(first)}>{text}</Link> : text}
      {s.waiting > 0 && ` · ${s.waiting} waiting for a classmate's answer`}
      {s.links.length > 1 && (
        <span className="yx-muted">
          {" ("}
          {s.links.map((l, i) => (
            <span key={`${l.module}/${l.session}`}>{i > 0 && ", "}<Link href={sessionHref(l)}>{l.session}</Link></span>
          ))}
          {")"}
        </span>
      )}
    </p>
  );
}

/** Classmates' Asks nobody has answered yet: a direct invitation to reply, above the ranked list. */
function OpenAsks({ asks, cohort }: { asks: BoardPost[]; cohort?: string }) {
  if (!asks.length) return null;
  const q = cohort ? `?cohort=${encodeURIComponent(cohort)}` : "";
  return (
    <div className="yx-board-asks">
      <p className="yx-board-asks-head">Waiting for an answer</p>
      <ul>
        {asks.map((a) => (
          <li key={a.id}>
            <span className="yx-muted">{a.author.split(" ")[0]} asked </span>
            <Link href={`/learn/board/${a.id}${q}`}>{a.title}</Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Pinned posts and the top 4 from the last 21 days, a Post button and "See all". Nothing without a cohort. */
function BoardPanel({ home, categories, me }: { home: BoardHome | null; categories: BoardCategory[]; me: Me }) {
  if (!home?.cohort) return null;
  const posts = [...home.pinned, ...home.top];
  const names = trackNames(me);
  // staff see the board of the cohort Home showed, not the first one in the board page's picker
  const cohort = isStaff(me) ? home.cohort : undefined;
  const q = cohort ? `cohort=${encodeURIComponent(cohort)}` : "";
  return (
    <section className="yx-home-section" aria-labelledby="board-title">
      <div className="yx-board-head">
        <h2 className="yx-section-title" id="board-title">Cohort board</h2>
        <Link href={`/learn/board?new=1${q ? `&${q}` : ""}`} className="yx-btn yx-btn-primary yx-btn-sm">Post</Link>
      </div>
      <OpenAsks asks={home.open_asks ?? []} cohort={cohort} />
      {posts.length ? (
        <ul className="yx-board-list yx-card">
          {posts.map((p) => <PostRow key={p.id} post={p} categories={categories} names={names} cohort={cohort} />)}
        </ul>
      ) : home.open_asks?.length ? null : (
        <p className="yx-muted">Nothing on the board yet. Ask the cohort something, share a resource, or plan a meetup.</p>
      )}
      <p className="yx-board-seeall"><Link href={`/learn/board${q ? `?${q}` : ""}`}>See all posts on the {home.cohort} board →</Link></p>
      <SessionQuestions s={home.sessions} />
    </section>
  );
}

// ------------------------------------------------------------- carry on
function CarryOn({ due, last, sim }: { due: ReviewDue[]; last?: ConversationSummary; sim?: { card: SimScenarioCard; run: SimScenarioCard["runs"][number] } }) {
  if (!due.length && !last && !sim) return null;
  return (
    <section style={{ marginTop: 18 }}>
      <h3 className="yx-group-title">Carry on</h3>
      <div className="yx-grid">
        {!!due.length && (
          <div className="yx-card yx-carry">
            <div className="yx-eyebrow">Due for review</div>
            <ul className="yx-carry-list">
              {due.slice(0, 3).map((d) => (
                <li key={`${d.module}/${d.unit}`}>
                  <Link href={`/learn/practice?module=${encodeURIComponent(d.module)}&unit=${encodeURIComponent(d.unit)}`}>{d.unit_title}</Link>
                  <span className="yx-muted"> · {d.module}</span>
                </li>
              ))}
            </ul>
            <p className="yx-muted yx-carry-note">
              {due.length > 3 ? `and ${due.length - 3} more. ` : ""}One question each keeps the idea fresh.
            </p>
          </div>
        )}
        {last && (
          <Link href={convHref(last)} className="yx-card yx-carry">
            <div className="yx-eyebrow">Last conversation</div>
            <div className="yx-carry-title">{last.title}</div>
            <p className="yx-muted yx-carry-note">{convLabel(last) || "Conversation"} · pick up where you left off →</p>
          </Link>
        )}
        {sim && (
          <Link href={`/learn/sim/${sim.run.id}`} className="yx-card yx-carry">
            <div className="yx-eyebrow">Simulation in progress</div>
            <div className="yx-carry-title">{sim.card.title}</div>
            <p className="yx-muted yx-carry-note">Day {sim.run.stage} as {sim.run.role} →</p>
          </Link>
        )}
      </div>
    </section>
  );
}

// -------------------------------------------------------------- modules
function ModuleCard({ m, summary }: { m: ModuleView; summary?: ModuleSummary }) {
  if (!m.available) {
    return (
      <div className="yx-card yx-module yx-module-soon">
        <span className="yx-tag">Coming soon</span>
        <h3>{m.title}</h3>
      </div>
    );
  }
  const units = summary?.units ?? m.units.length;
  const mastered = summary?.mastered ?? 0;
  const pct = units ? Math.round((mastered / units) * 100) : 0;
  return (
    <Link href={`/learn/module/${encodeURIComponent(m.code)}`} className="yx-card yx-module yx-module-link">
      <div className="yx-eyebrow">{m.code}</div>
      <h3>{m.title}</h3>
      <div className="yx-progress" aria-label={`${mastered} of ${units} units mastered`}>
        <span style={{ width: `${pct}%` }} />
      </div>
      <p className="yx-muted yx-module-meta">
        {summary?.practised ? `${mastered} of ${units} units mastered` : `${units} units`}
        {summary?.due ? <> · <b className="yx-due-text">{summary.due} due for review</b></> : null}
      </p>
      <span className="yx-module-open">Open module →</span>
    </Link>
  );
}

function ProgrammeSection({ p, summary }: { p: ProgrammeView; summary: Record<string, ModuleSummary> }) {
  const track = p.tracks.find((t) => t.code === p.track);
  const groups: [string, ModuleView[]][] = track
    ? [
        ["Core modules", track.core],
        [`Specialisation: ${track.name}`, track.specialisation],
      ]
    : p.tracks.length
      ? p.tracks.map((t) => [t.name, [...t.core, ...t.specialisation]] as [string, ModuleView[]])
      : [["Modules", p.modules]];
  return (
    <section style={{ marginTop: 12 }}>
      <p className="yx-muted" style={{ margin: "0 0 4px" }}>
        {p.name}{track ? `, ${track.name} track` : ""}
      </p>
      {groups.map(([label, mods]) =>
        mods.length ? (
          <div key={label} style={{ marginTop: 14 }}>
            <h3 className="yx-group-title">{label}</h3>
            <div className="yx-grid">
              {mods.map((m) => <ModuleCard key={m.code} m={m} summary={summary[m.code]} />)}
            </div>
          </div>
        ) : null,
      )}
    </section>
  );
}

export default function LearnHome() {
  const router = useRouter();
  const { me, error, reload } = useMe();
  const [recent, setRecent] = useState<ConversationSummary[]>([]);
  const [allProgrammes, setAllProgrammes] = useState<ProgrammeView[]>([]);
  const [due, setDue] = useState<ReviewDue[]>([]);
  const [summary, setSummary] = useState<Record<string, ModuleSummary>>({});
  const [sims, setSims] = useState<SimScenarioCard[]>([]);
  const [week, setWeek] = useState<WeekView | null>(null);
  const [news, setNews] = useState<AnnouncementList | null>(null);
  const [fresh2, setFresh2] = useState<WhatsNew | null>(null);
  const [faculty, setFaculty] = useState<FacultyView[]>([]);
  const [board, setBoard] = useState<BoardHome | null>(null);
  const [boardCats, setBoardCats] = useState<BoardCategory[]>([]);

  useEffect(() => {
    if (me && !me.onboarded && !me.is_staff) router.replace("/learn/onboarding");
  }, [me, router]);
  useEffect(() => {
    if (!me) return;
    // each loads on its own: one failing never blanks the page
    yaxa.conversations().then(setRecent).catch(() => {});
    yaxa.practiceReview().then((r) => setDue(r.due)).catch(() => {});
    yaxa.practiceSummary().then((r) => setSummary(r.modules)).catch(() => {});
    yaxa.simScenarios().then(setSims).catch(() => {});
    yaxa.week().then(setWeek).catch(() => {});
    yaxa.announcements().then(setNews).catch(() => {});
    yaxa.whatsNew().then(setFresh2).catch(() => {});
    yaxa.faculty().then(setFaculty).catch(() => {});
    // loading Home doesn't mark the board seen; opening the board does
    yaxa.boardHome().then((b) => {
      setBoard(b);
      if (b.cohort) yaxa.boardCategories().then(setBoardCats).catch(() => {});
    }).catch(() => {});
    if (me.is_staff && !me.enrolments.length) yaxa.catalog().then((c) => setAllProgrammes(c.programmes)).catch(() => {});
  }, [me]);

  if (error) return <div className="yx"><FullPageMessage><p className="yx-error">{error}</p></FullPageMessage></div>;
  if (!me) return <div className="yx"><FullPageMessage><p className="yx-muted">Loading…</p></FullPageMessage></div>;

  // never greet someone by an email address: "pranay@takshashila.org.in" becomes "Pranay"
  const shown = me.display_name.includes("@") ? me.display_name.split("@")[0].replace(/[._-]+/g, " ") : me.display_name;
  const first = shown.split(" ")[0].replace(/^./, (c) => c.toUpperCase());
  const enrolled = !!me.enrolments.length || me.is_staff;
  const activeSim = sims.flatMap((card) => card.runs.filter((r) => r.stage <= 5).map((run) => ({ card, run })))[0];
  const fresh = !due.length && !recent.length && !activeSim;

  return (
    <div className="yx">
      <LearnHeader me={me} />
      <main className="yx-page">
        <div className="yx-eyebrow">This week{week?.cohort ? ` · ${week.cohort}` : ""}</div>
        <h1 style={{ margin: "6px 0 4px" }}>Welcome, {first}.</h1>
        {enrolled && <WeekRhythm />}
        <NewSince news={fresh2} />
        <AnnouncementStrip list={news} />

        {!enrolled && <EnrolPicker onDone={reload} />}
        {/* the week and the cohort board side by side on a wide screen, so the board is seen without scrolling */}
        <div className={week?.cohort && board?.cohort ? "yx-home-pair" : undefined}>
          <ThisWeek week={week} />
          <BoardPanel home={board} categories={boardCats} me={me} />
        </div>
        {enrolled && !week?.cohort && fresh && (
          <p className="yx-lede">Open a module below to start. Each week follows the same rhythm: Learn and Check for each session, one step of your policy brief, then the live session.</p>
        )}

        {enrolled && (
          <WaysToLearn week={week} due={due} faculty={faculty} firstModule={me.allowed_modules[0]} cohort={week?.cohort ?? news?.cohort} />
        )}

        <section className="yx-home-section">
          <h2 className="yx-section-title">Your modules</h2>
          <p style={{ margin: "0 0 10px" }}><Link href="/learn/progress">My course so far →</Link></p>
          {me.enrolments.map((p) => <ProgrammeSection key={p.code} p={p} summary={summary} />)}
          {me.is_staff && !me.enrolments.length && (
            <>
              <p className="yx-muted">You&apos;re an admin, so you see every programme. A student sees only their own track.</p>
              {allProgrammes.map((p) => <ProgrammeSection key={p.code} p={p} summary={summary} />)}
            </>
          )}
        </section>

        {enrolled && (
          <details className="yx-fold yx-more">
            <summary>More: carry on, past conversations, your account</summary>
            <CarryOn due={due} last={recent[0]} sim={activeSim} />
            {recent.length > 1 && (
              <section style={{ marginTop: 18 }}>
                <h3 className="yx-group-title">Your conversations</h3>
                <ul className="yx-conv-list">
                  {recent.slice(1, 9).map((c) => (
                    <li key={c.id}>
                      <Link href={convHref(c)}>{c.title}</Link>
                      <span className="yx-muted"> · {convLabel(c) || "Conversation"}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <p className="yx-muted" style={{ marginTop: 18 }}>
              <Link href="/learn/onboarding">Edit your profile</Link>
            </p>
          </details>
        )}
      </main>
    </div>
  );
}

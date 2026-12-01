"use client";

/**
 * "Ways to learn" on the student's home: every way to study in Yaxa, grouped by what the student is trying
 * to do rather than where the feature lives. Each item says in one line when to use it; live counts
 * (practice due, this week's brief step) make it current. Module pages keep their own in-context links.
 */
import Link from "next/link";

import type { FacultyView, ReviewDue, WeekView } from "@/lib/yaxa-api";

type Item = { label: string; href?: string; when: string; badge?: string };
type Group = { title: string; items: Item[] };

const firstName = (name: string) => name.split(" ")[0];

export function WaysToLearn({ week, due, faculty, firstModule, cohort }: {
  week: WeekView | null; due: ReviewDue[]; faculty: FacultyView[]; firstModule?: string; cohort?: string | null;
}) {
  const voices = faculty.filter((f) => f.ready);
  const recap = week?.sessions.find((s) => s.transcript_ready);
  const recapHref = recap ? `/learn/chat/new?${new URLSearchParams({ module: recap.module, unit: recap.code })}` : undefined;
  const practiceHref = due.length
    ? `/learn/practice?${new URLSearchParams({ module: due[0].module, unit: due[0].unit })}`
    : firstModule ? `/learn/practice?${new URLSearchParams({ module: firstModule })}` : undefined;
  const b = week?.brief;
  const briefBadge = b?.step ? `step ${b.step} open` : b?.name_problem ? "name your problem" : b?.final && b.week !== null ? "final week" : undefined;

  const groups: Group[] = [
    {
      title: "Understand an idea",
      items: [
        { label: "Ask Yaxa", href: "/learn/chat/new?scope=programme", when: "Any question on the readings. Yaxa answers from all your modules and shows the passages." },
        { label: "Let Yaxa question you", href: "/learn/chat/new?scope=programme&mode=socratic", when: "Think you've got it? Yaxa asks, you answer, it probes the gaps." },
        { label: "Recap a live session", href: recapHref, when: recap ? `${recap.code}'s recording is ready: ask what was discussed.` : "Once a Saturday recording is transcribed, ask Yaxa what was discussed." },
      ],
    },
    {
      title: "Hear different views",
      items: [
        ...voices.map((f) => ({
          label: `Ask ${firstName(f.name)}`,
          href: `/learn/chat/new?${new URLSearchParams({ scope: "programme", faculty: f.slug })}`,
          when: `An AI based on ${f.name}'s public writing, citing it and the readings.`,
        })),
        { label: "Put a question to a faculty panel", href: "/learn/panel", when: "Two or three faculty voices answer, respond to each other, and Yaxa sums up where they differ." },
      ],
    },
    {
      title: "Test yourself",
      items: [
        { label: "Session checks", href: "#this-week", when: "Five questions per session, in This week above. Retake as often as you like." },
        { label: "Practice questions", href: practiceHref, badge: due.length ? `${due.length} due` : undefined, when: "Short questions that come back just as you're about to forget. Marked, as feedback." },
      ],
    },
    {
      title: "Apply it",
      items: [
        { label: "My policy brief", href: "/learn/brief", badge: briefBadge, when: "Your own problem, one framework step a week. Private; Yaxa questions it, never writes it." },
        { label: "Policy simulations", href: "/learn/sim", when: "Take a role in a real policy decision over five days. Yaxa plays everyone else." },
      ],
    },
    {
      title: "Ask people",
      items: [
        { label: "Class questions", href: firstModule ? `/learn/module/${encodeURIComponent(firstModule)}` : undefined, when: "Under any session: ask, Yaxa drafts an answer, faculty confirm or correct it." },
        ...(cohort ? [
          { label: `${cohort} board`, href: "/learn/board", when: "The whole cohort: ask, share a resource or something you wrote, plan a meetup." },
          { label: `${cohort} chat`, href: "/learn/cohort", when: "Quick messages with your track. The cohort channel's earlier messages stay readable." },
        ] : []),
      ],
    },
  ];

  return (
    <section className="yx-home-section" aria-labelledby="ways-title">
      <h2 className="yx-section-title" id="ways-title">Ways to learn</h2>
      <div className="yx-ways">
        {groups.map((g) => (
          <div key={g.title} className="yx-card yx-ways-group">
            <h3 className="yx-group-title">{g.title}</h3>
            <ul>
              {g.items.map((it) => (
                <li key={it.label}>
                  {it.href ? <Link href={it.href} className="yx-ways-link">{it.label}</Link> : <span className="yx-ways-link is-off">{it.label}</span>}
                  {it.badge && <span className="yx-ways-badge">{it.badge}</span>}
                  <p className="yx-muted">{it.when}</p>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <p className="yx-muted" style={{ margin: "8px 0 0", fontSize: 14 }}>
        How these fit into a week: <Link href="/learn/how-it-works">How Yaxa works</Link>
      </p>
    </section>
  );
}

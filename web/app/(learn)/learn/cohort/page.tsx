"use client";

/**
 * The cohort chat is retired: the cohort talks on the board now. Old links and
 * bookmarks to /learn/cohort land on the board (keeping ?cohort= for staff).
 * The old messages stay on the server; nobody can post to chat any more.
 */
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";

function ToBoard() {
  const router = useRouter();
  const cohort = useSearchParams().get("cohort");
  useEffect(() => {
    router.replace(`/learn/board${cohort ? `?cohort=${encodeURIComponent(cohort)}` : ""}`);
  }, [router, cohort]);
  return null;
}

export default function CohortChatMoved() {
  return <Suspense fallback={null}><ToBoard /></Suspense>;
}

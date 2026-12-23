import { JournalEditor } from "@/components/diary/DynamicJournalEditor"
import { Onboarding } from "@/components/Onboarding"
import { cookies } from "next/headers"
import { redirect } from "next/navigation"

export default async function HomePage({
  searchParams,
}: {
  searchParams: Promise<{ date?: string | string[] }>
}) {
  const cookieStore = await cookies();
  const sessionCookie = cookieStore.get('session');

  if (!sessionCookie || !sessionCookie.value) {
    redirect('/login');
  }

  // /?date=YYYY-MM-DD opens that day. The browser decides which day is today, since
  // only it knows the writer's time zone.
  const { date } = await searchParams;
  const entryDate = typeof date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : null;

  return (
    <div className="h-full w-full max-w-5xl mx-auto flex justify-center fade-in">
      {/* key remounts the editor when switching between days. */}
      <JournalEditor key={entryDate ?? "today"} entryDate={entryDate} />
      <Onboarding />
    </div>
  )
}

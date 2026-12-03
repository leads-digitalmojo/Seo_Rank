import Link from "next/link";
import { ApiStatus } from "@/components/api-status";
import { Button } from "@/components/ui/button";

const tools = [
  {
    name: "Keyword research",
    text: "Related keywords with volume, difficulty and cost per click. The cost is shown before you run it.",
  },
  {
    name: "Rank tracking",
    text: "Daily positions for the keywords you care about, with history.",
  },
  {
    name: "Site audit",
    text: "Crawl a site and get its issues grouped by severity, each with a fix hint.",
  },
  {
    name: "Usage and budget",
    text: "What every tool run cost, against a monthly cap per organization.",
  },
];

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-12 px-6 py-20">
      <header className="flex flex-col gap-4">
        <p className="text-sm font-medium text-muted-foreground">Dhrona SEO</p>
        <h1 className="text-4xl font-semibold tracking-tight text-balance">
          What to fix, what to target, and where you rank.
        </h1>
        <p className="max-w-prose text-lg text-muted-foreground text-pretty">
          An in-house SEO platform for Dhrona AI&apos;s sites.
        </p>
        <Button size="lg" className="self-start" render={<Link href="/app" />} nativeButton={false}>
          Open the app
        </Button>
      </header>

      <section aria-labelledby="tools-heading" className="flex flex-col gap-6">
        <h2 id="tools-heading" className="text-sm font-medium text-muted-foreground">
          Phase 1 tools
        </h2>
        <dl className="grid gap-x-10 gap-y-6 sm:grid-cols-2">
          {tools.map((t) => (
            <div key={t.name} className="flex flex-col gap-1">
              <dt className="font-medium">{t.name}</dt>
              <dd className="text-sm text-muted-foreground">{t.text}</dd>
            </div>
          ))}
        </dl>
      </section>

      <footer className="mt-auto border-t pt-6">
        <ApiStatus />
      </footer>
    </main>
  );
}

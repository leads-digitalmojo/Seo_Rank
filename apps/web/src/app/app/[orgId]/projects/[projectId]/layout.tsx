"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { FormError } from "@/components/form-error";
import { useProjectContext } from "@/components/app/project";

const TABS = [
  { href: "keywords", label: "Keyword research" },
  { href: "domain", label: "Domain overview" },
  { href: "tracking", label: "Tracked keywords" },
  { href: "audits", label: "Site audit" },
];

export default function ProjectLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const pathname = usePathname();
  const { project } = useProjectContext(orgId, projectId);
  const base = `/app/${orgId}/projects/${projectId}`;

  return (
    <>
      <div className="flex flex-col gap-1">
        <Link
          href={`/app/${orgId}`}
          className="text-sm text-muted-foreground hover:text-foreground"
        >
          ← Projects
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight">
          {project.data?.name ?? "Project"}
        </h1>
        {project.data && (
          <p className="text-sm text-muted-foreground">
            {project.data.domain} · {project.data.country_code} ·{" "}
            {project.data.language_code}
          </p>
        )}
        <FormError error={project.error} />
      </div>
      <nav className="-mt-4 flex gap-1 border-b" aria-label="Project sections">
        {TABS.map((tab) => {
          const active = pathname.startsWith(`${base}/${tab.href}`);
          return (
            <Link
              key={tab.href}
              href={`${base}/${tab.href}`}
              aria-current={active ? "page" : undefined}
              className={
                "-mb-px border-b-2 px-3 py-2 text-sm " +
                (active
                  ? "border-primary font-medium text-foreground"
                  : "border-transparent text-muted-foreground hover:text-foreground")
              }
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>
      {children}
    </>
  );
}

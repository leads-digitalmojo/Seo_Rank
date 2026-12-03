import { Suspense } from "react";
import { AcceptInvite } from "./accept-invite";

export const metadata = { title: "Join organization · Dhrona SEO" };

export default function InvitePage() {
  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-6 px-6 py-16">
      <Suspense>
        <AcceptInvite />
      </Suspense>
    </main>
  );
}

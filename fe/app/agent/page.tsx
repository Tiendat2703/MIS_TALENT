import { Suspense } from "react";

import { PageTransition } from "@/components/ui/page-transition";
import { AgentWorkspace } from "./agent-workspace";

// AgentWorkspace reads ?scenario= through useSearchParams. A statically
// prerendered page that does so must sit under a Suspense boundary or the
// production build fails, even though dev renders on demand and looks fine.
function AgentWorkspaceFallback() {
  return (
    <div className="min-h-[100dvh] bg-[var(--fin-bg)]">
      <div className="mx-auto w-full max-w-[1440px] animate-pulse px-4 pt-28 sm:px-6 sm:pt-32 lg:px-8 xl:px-10">
        <div className="h-8 w-72 rounded-lg bg-white/[0.06]" />
        <div className="mt-4 h-4 w-96 rounded bg-white/[0.04]" />
        <div className="mt-8 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <div className="h-40 rounded-xl bg-white/[0.04]" />
          <div className="h-40 rounded-xl bg-white/[0.04]" />
          <div className="h-40 rounded-xl bg-white/[0.04]" />
          <div className="h-40 rounded-xl bg-white/[0.04]" />
        </div>
      </div>
    </div>
  );
}

export default function AgentPage() {
  return (
    <PageTransition>
      <Suspense fallback={<AgentWorkspaceFallback />}>
        <AgentWorkspace />
      </Suspense>
    </PageTransition>
  );
}

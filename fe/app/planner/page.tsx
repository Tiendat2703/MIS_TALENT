import type { Metadata } from "next";

import Bar from "@/components/ui/about/Bar";
import { PageTransition } from "@/components/ui/page-transition";
import { PlannerWorkspace } from "./planner-workspace";

export const metadata: Metadata = {
  title: "Crisis Planner | MIS Agent",
  description: "Nhập Crisis Card, kiểm tra mapping và xác nhận bản nháp thay đổi.",
};

export default function PlannerPage() {
  return (
    <PageTransition>
      <main className="relative min-h-[100dvh] overflow-x-clip bg-[var(--fin-bg)] px-4 pb-10 pt-28 text-[var(--fin-text)] sm:px-6 sm:pt-32 lg:px-8 xl:px-10">
        <Bar />
        <PlannerWorkspace />
      </main>
    </PageTransition>
  );
}

import type { Metadata } from "next";

import Bar from "@/components/ui/about/Bar";
import { GraphExplorer } from "./graph-explorer";

export const metadata: Metadata = {
  title: "Calculation Graph | FinWise",
  description:
    "Khám phá quan hệ giữa hợp đồng, chỉ số tài chính, quy tắc rủi ro và quyết định.",
};

export default function GraphPage() {
  return (
    <main className="relative min-h-[100dvh] w-full overflow-x-clip bg-[radial-gradient(circle_at_9%_0%,rgba(52,211,153,.055),transparent_28%),var(--fin-bg)] px-4 pb-10 pt-28 text-[var(--fin-text)] sm:px-6 lg:px-8 xl:px-10">
      <Bar
        align="right"
        title={
          <span className="hidden shrink-0 items-center gap-2 text-sm font-semibold tracking-[-0.02em] text-[var(--fin-text)] sm:flex">
            <span
              className="size-2 rounded-sm bg-emerald-300"
              aria-hidden="true"
            />
            Calculation graph
          </span>
        }
      />

      <div className="mx-auto w-full max-w-[1600px]">
        <header className="mb-6 max-w-3xl">
          <h1 className="text-3xl font-semibold tracking-[-0.04em] text-[var(--fin-text)] sm:text-4xl">
            Bản đồ phụ thuộc tính toán
          </h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-[var(--fin-muted)] sm:text-base">
            Theo dõi cách dữ liệu hợp đồng đi qua chỉ số tài chính, quy tắc rủi
            ro và quyết định cuối cùng.
          </p>
        </header>

        <GraphExplorer />
      </div>
    </main>
  );
}

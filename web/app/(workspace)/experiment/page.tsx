"use client";

import dynamic from "next/dynamic";

const ExperimentLab = dynamic(
  () => import("@/features/experiment/ExperimentLab"),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-full items-center justify-center text-sm text-[var(--muted-foreground)]">
        正在加载实验场…
      </div>
    ),
  },
);

export default function ExperimentPage() {
  return <ExperimentLab />;
}

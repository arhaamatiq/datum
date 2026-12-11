import { Suspense } from "react";
import AssemblyDetailView from "@/components/AssemblyDetailView";

export default async function AssemblyPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-border-subtle bg-surface-1 p-12 text-center text-sm text-slate-400">
          Loading Assembly Review Console...
        </div>
      }
    >
      <AssemblyDetailView assemblyIdOrSlug={id} />
    </Suspense>
  );
}

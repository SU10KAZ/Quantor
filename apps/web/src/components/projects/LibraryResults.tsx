'use client';

import { readCadModelIfc, readCadProjectCounts, type ProjectSummary } from '@quantor/api-client';
import { useQueries } from '@tanstack/react-query';
import Link from 'next/link';

import { Button, EmptyState } from '@/components/ui';
import { formatWhen } from '@/lib/format';
import { COUNTS_BATCH } from '@/lib/overview/queries';
import { ifcCheckHref, PROJECT_SECTION_LABELS } from '@/lib/project-sections';
import { unwrap } from '@/lib/queries';
import { IfcPreview } from './IfcPreview';
import { ProjectsGrid } from './ProjectsGrid';

export type LibraryTab = 'all' | 'review' | 'ifc';
interface IProps {
  projects: readonly ProjectSummary[];
  rows: boolean;
  tab: LibraryTab;
}

/** Запросы для фильтров запускаются только при их открытии. Основной список по-прежнему ленивый. */
export const LibraryResults = ({ projects, rows, tab }: IProps) => {
  const ids = projects.filter((p) => p.sheet_count > 0).map((p) => p.id);
  const batches = Array.from({ length: Math.ceil(ids.length / COUNTS_BATCH) }, (_, n) =>
    ids.slice(n * COUNTS_BATCH, (n + 1) * COUNTS_BATCH),
  );
  const checks = useQueries({
    queries:
      tab !== 'review'
        ? []
        : batches.map((batch) => ({
            queryKey: ['cad', 'project-counts', batch],
            staleTime: 15000,
            retry: false,
            queryFn: async () =>
              unwrap(
                await readCadProjectCounts({ throwOnError: true, query: { project_id: batch } }),
              ),
          })),
  });
  const exports = useQueries({
    queries:
      tab !== 'ifc'
        ? []
        : projects.map(({ id }) => ({
            queryKey: ['cad-model-ifc', id],
            staleTime: 0,
            retry: false,
            queryFn: async ({ signal }: { signal: AbortSignal }) =>
              unwrap(
                await readCadModelIfc({ throwOnError: true, path: { project_id: id }, signal }),
              ),
          })),
  });
  if (tab === 'all') return <ProjectsGrid projects={projects} rows={rows} />;
  const selected = tab === 'review' ? checks : exports;
  const pending = selected.some((q) => q.isPending);
  const failed = selected.some((q) => q.isError);
  const review = new Set(
    checks.flatMap((q) =>
      (q.data ?? []).filter((row) => row.sheets_review > 0).map((row) => row.project_id),
    ),
  );
  const ready = projects.filter((p) => review.has(p.id));
  const files = projects.flatMap((p, i) => {
    const file = exports[i]?.data?.file;
    return file ? [{ p, file }] : [];
  });
  return (
    <>
      {tab === 'ifc' && (
        <p className="text-sm text-muted">
          Последние выгрузки принятых моделей. Предварительные IFC по томам доступны в разделе
          «Здание».
        </p>
      )}
      {pending && <p role="status">Проверяем проекты…</p>}
      {failed && (
        <div role="alert" className="q-flex">
          Часть проектов недоступна.
          <Button
            onClick={() =>
              selected.forEach((q) => {
                if (q.isError) void q.refetch();
              })
            }
          >
            Повторить
          </Button>
        </div>
      )}
      {tab === 'review' && ready.length > 0 && <ProjectsGrid projects={ready} rows={rows} />}
      {tab === 'ifc' &&
        files.map(({ p, file }) => (
          <div key={p.id} className="q-file">
            <Link
              href={'/projects/' + p.id}
              className="min-w-0 flex-1 font-semibold hover:text-accent [overflow-wrap:anywhere]"
            >
              {p.name}
            </Link>
            <span className="text-sm text-muted">{formatWhen(file.created_at)}</span>
            <Link
              className="q-ifc-go"
              prefetch={false}
              href={ifcCheckHref(p.id)}
              aria-label={`${PROJECT_SECTION_LABELS.ifc} · ${p.name}`}
            >
              {PROJECT_SECTION_LABELS.ifc}
            </Link>
            <IfcPreview model={{ projectId: p.id, jobId: file.job_id }} />
          </div>
        ))}
      {!failed && !pending && !ready.length && !files.length && (
        <EmptyState
          title={tab === 'review' ? 'Нет листов на проверке' : 'Готовых IFC пока нет'}
          description="В текущей выборке проектов."
        />
      )}
    </>
  );
};

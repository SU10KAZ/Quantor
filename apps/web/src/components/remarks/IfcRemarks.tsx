'use client';
import Link from 'next/link';
import { Button } from '@/components/ui';
import { openFrames } from '@/lib/cad/ifc-questions';
import { reviewSheets } from '@/lib/cad/ifc-review-queue';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { useOpenSheet } from '@/lib/overview/use-open-sheet';
import { useReturnRow } from '@/lib/overview/use-return-row';
import { ifcCheckHref } from '@/lib/project-sections';

export function IfcRemarks({ projectId }: { projectId: string }) {
  const masks = useBuildingMasks(projectId, true);
  const { open, error, pending } = useOpenSheet(projectId, true);
  const notes = reviewSheets(masks.data?.sources ?? [], true).flatMap((row) =>
    openFrames(row.sheet).map((note) => ({ ...note, row })),
  );
  useReturnRow(notes.length > 0);
  return (
    <section className="min-h-0 overflow-y-auto p-5" aria-label="Замечания на листах КР">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <h2 className="text-lg font-semibold">
          Открытые рамки КР{masks.data ? ' · ' + notes.length : ''}
        </h2>
        <Link className="text-accent underline" href={ifcCheckHref(projectId)}>
          Проверка IFC
        </Link>
      </div>
      {masks.isPending && <p role="status">Загружаем замечания…</p>}
      {masks.isError && (
        <Button onClick={() => void masks.refetch()}>Не удалось загрузить рамки · Повторить</Button>
      )}
      {masks.isSuccess && !notes.length && <p role="status">Открытых рамок на листах КР нет.</p>}
      {error && <p role="alert">{error}</p>}
      <ul>
        {notes.map(({ row, i, frame }) => {
          const id = 'sheet-' + row.sheet.id + '-' + i;
          return (
            <li
              id={id}
              key={id}
              className="flex flex-wrap gap-3 justify-between items-center py-4 border-b border-border"
            >
              <div className="min-w-0 [overflow-wrap:anywhere]">
                <p className="text-sm text-muted">
                  {row.file} · Лист {row.sheet.page_index} · Рамка №{i + 1}
                </p>
                <p>{frame.comment}</p>
              </div>
              {row.state === 'blocked' ? (
                <span>Ждём контуры листа</span>
              ) : (
                <Button
                  disabled={!!pending}
                  onClick={() => {
                    const url = new URL(location.href);
                    url.hash = id;
                    window.history.replaceState(null, '', url);
                    open(row, true, { index: i, version: row.sheet.updated_at });
                  }}
                >
                  Показать на листе
                </Button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

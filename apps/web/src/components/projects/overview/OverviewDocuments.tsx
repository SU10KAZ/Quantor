'use client';

import type { FC, ReactNode } from 'react';

import { ErrorState, Skeleton } from '@/components/ui';
import { errorMessage, extractCode } from '@/lib/errors';
import type { IOverviewDocuments } from '@/lib/overview/use-overview-documents';

import { DocumentLine } from './DocumentLine';

interface IOverviewDocumentsProps {
  readonly documents: IOverviewDocuments;
  readonly openId: string | null;
  /** Идущий или упавший импорт файлов. */
  readonly status: ReactNode;
  readonly onToggle: (documentId: string) => void;
  readonly onAdd?: (() => void) | undefined;
  readonly onShowAll: () => void;
  /** Обработка открытого документа под его строкой; `null` - она открыта сбоку. */
  readonly details: ReactNode;
}

/** Документов в проекте бывают десятки: на «Обзоре» первые, остальные - в «Обработке». */
const FIRST_COUNT = 8;

const LINK =
  'inline-flex min-h-[44px] cursor-pointer flex-none items-center text-md text-accent underline-offset-4 hover:underline';

export const OverviewDocuments: FC<IOverviewDocumentsProps> = ({
  documents,
  openId,
  status,
  onToggle,
  onAdd,
  onShowAll,
  details,
}) => {
  const { items, grouped, counts } = documents;
  const calc = grouped.calc.flatMap((group) => group.entries.map((entry) => entry.document));
  // Первыми - файлы с планами: по ним идёт проверка. Нет файлов для расчёта - показываем остальные.
  const ordered = [...(calc.length > 0 ? calc : items)].sort(
    (a, b) => Number(counts.has(b.id)) - Number(counts.has(a.id)),
  );
  const first = ordered.slice(0, FIRST_COUNT);
  const opened = items.find((document) => document.id === openId);
  const lines = opened && !first.includes(opened) ? [...first, opened] : first;

  return (
    <section aria-label="Документы">
      <header className="flex items-center justify-between gap-[var(--s-4)]">
        <div className="flex min-h-[44px] flex-wrap items-center gap-x-[var(--s-4)] gap-y-[var(--s-2)]">
          <h2 className="m-0 text-lg font-semibold">Документы</h2>
          {status}
        </div>
        {onAdd && items.length > 0 && (
          <button type="button" onClick={onAdd} className={LINK}>
            + Добавить файлы
          </button>
        )}
      </header>

      {documents.toggleError !== null && (
        <p role="alert" className="m-0 my-[var(--s-3)] text-sm text-danger">
          Не удалось изменить состав расчёта: {errorMessage(extractCode(documents.toggleError))}
        </p>
      )}

      {documents.pending && (
        <div role="status" aria-label="Загружаются документы">
          {[0, 1, 2].map((row) => (
            <div key={row} className="flex h-[49px] items-center border-b border-border">
              <Skeleton className="h-[16px] w-[60%]" />
            </div>
          ))}
        </div>
      )}
      {documents.failed && (
        <ErrorState title="Не удалось загрузить документы" onRetry={documents.refetch} />
      )}
      {!documents.pending && !documents.failed && items.length === 0 && (
        <p className="m-0 py-[var(--s-4)] text-md text-muted">
          Загрузите PDF или распознанный пакет — файлы появятся здесь
        </p>
      )}

      <ul className="m-0 list-none p-0">
        {lines.map((document) => (
          <DocumentLine
            key={document.id}
            document={document}
            revisions={documents.revisions.get(document.id)?.items ?? null}
            counts={counts.get(document.id) ?? null}
            activity={documents.activity.get(document.id) ?? null}
            open={document.id === openId}
            onToggle={() => onToggle(document.id)}
          >
            {document.id === openId ? details : null}
          </DocumentLine>
        ))}
      </ul>

      {items.length > first.length && (
        <button type="button" onClick={onShowAll} className={LINK}>
          Все документы: {items.length}
        </button>
      )}
    </section>
  );
};

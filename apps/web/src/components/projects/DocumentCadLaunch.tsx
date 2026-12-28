'use client';

import type { CadMonolithRevisionRead } from '@quantor/api-client';
import { useState, type FC } from 'react';

import { MonolithLaunch } from '@/components/cad/MonolithLaunch';
import { Button } from '@/components/ui';
import type { SectionId } from '@/lib/documentSections';

import { CadBulkLaunchBar, type ICadBulkLaunchBarProps } from './CadBulkLaunchBar';
import { CadMonolithStagesBar } from './CadMonolithStagesBar';

/** Чем строят CAD документа: по листам (планы АР) или всем томом сразу (схемы КР). */
export type CadLaunchWay = 'sheets' | 'volume';

/**
 * Способ по разделу документа и признаку тома КР; `null` - раздел не узнан, способ выбирает человек.
 * Остальные разделы (ИОС и прочие) строятся по листам: схем КР в них нет.
 */
export const cadLaunchWay = (section: SectionId | null, isKr: boolean): CadLaunchWay | null => {
  if (section === 'ar') return 'sheets';
  if (section === 'kr' || isKr) return 'volume';
  return section === null || section === 'other' ? null : 'sheets';
};

interface IDocumentCadLaunchProps {
  readonly projectId: string;
  readonly revisionId: string;
  /** `null` - способ ещё не выбран. */
  readonly way: CadLaunchWay | null;
  /** Признак тома КР ещё читается: выбор показывать рано. */
  readonly pending: boolean;
  readonly onChoose: (way: CadLaunchWay) => void;
  /** Том КР; нет - не прочитан. */
  readonly volume: CadMonolithRevisionRead | null;
  readonly sheets: Omit<ICadBulkLaunchBarProps, 'secondary'>;
}

/** Построение CAD документа: одна главная кнопка, второй способ - в свёрнутом блоке. */
export const DocumentCadLaunch: FC<IDocumentCadLaunchProps> = ({
  projectId,
  revisionId,
  way,
  pending,
  onChoose,
  volume,
  sheets,
}) => {
  const [otherOpen, setOtherOpen] = useState(false);

  const launchOf = (kind: CadLaunchWay, secondary: boolean) =>
    kind === 'sheets' ? (
      <CadBulkLaunchBar {...sheets} secondary={secondary} />
    ) : (
      <div className="flex min-w-0 flex-col gap-[var(--s-3)]">
        <MonolithLaunch projectId={projectId} revisionId={revisionId} secondary={secondary} />
        {volume && (
          <CadMonolithStagesBar projectId={projectId} revisionId={revisionId} data={volume} />
        )}
      </div>
    );
  // Работа вторым способом уже есть: прятать её ход, фильтр и пересчёт устаревших нельзя.
  const otherBusy =
    way === 'volume'
      ? sheets.selectedCount > 0 || sheets.total > 0 || sheets.staleCount > 0
      : (volume?.total_sheets ?? 0) > 0 || Boolean(volume?.latest_job);

  return (
    <section
      aria-label="Построение контуров"
      className="flex min-w-0 flex-col gap-[var(--s-3)] rounded-[var(--radius-sm)] border border-border bg-surface-muted/25 px-[var(--s-4)] py-[var(--s-3)]"
    >
      {way === null ? (
        pending ? (
          <p role="status" className="m-0 text-xs text-muted">
            Определяем, как строить контуры…
          </p>
        ) : (
          <div
            role="group"
            aria-label="Как построить контуры"
            className="flex flex-wrap items-center gap-[var(--s-3)]"
          >
            <p className="m-0 text-sm">Раздел документа не определён. Как построить контуры?</p>
            <Button compact className="max-md:h-[44px]" onClick={() => onChoose('sheets')}>
              По планам АР
            </Button>
            <Button compact className="max-md:h-[44px]" onClick={() => onChoose('volume')}>
              По схемам КР
            </Button>
          </div>
        )
      ) : (
        <>
          {launchOf(way, false)}
          <details
            open={otherOpen || otherBusy}
            onToggle={(event) => setOtherOpen(event.currentTarget.open)}
            className="min-w-0 border-t border-border pt-[var(--s-2)]"
          >
            <summary className="min-h-[32px] cursor-pointer content-center text-xs text-muted max-md:min-h-[44px]">
              Другой способ построения
            </summary>
            <div className="min-w-0 pt-[var(--s-3)]">
              {launchOf(way === 'sheets' ? 'volume' : 'sheets', true)}
            </div>
          </details>
        </>
      )}
    </section>
  );
};

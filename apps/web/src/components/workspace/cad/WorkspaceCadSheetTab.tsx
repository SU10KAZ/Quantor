'use client';

import type { FC, ReactNode } from 'react';

import { CadJobDetail } from '@/components/cad/CadJobDetail';
import { CadResult } from '@/components/cad/CadResult';
import { CadFilesSection } from '@/components/cad/viewer/CadFilesSection';
import { MonolithLaunch } from '@/components/cad/MonolithLaunch';
import { CadScaleSection } from '@/components/cad/viewer/CadScaleSection';
import { CadViewHeader } from '@/components/cad/viewer/CadViewHeader';
import { ErrorState, Skeleton } from '@/components/ui';
import { formatFloorTitle, formatFloorTitleFull } from '@/lib/cad/floor-title';
import { SOURCE_SHEET_NOTE } from '@/lib/tender/sources';

import { CadMonolithLayers, CadMonolithPanel, hasMonolithLayers } from './CadMonolithPanel';
import { CadMonolithSheetSpec } from './CadMonolithSheetSpec';
import type { IWorkspaceCadSideProps } from './types';

type IWorkspaceCadSheetTabProps = Pick<
  IWorkspaceCadSideProps,
  | 'sheetLabel'
  | 'floorTitle'
  | 'job'
  | 'viewLoading'
  | 'viewError'
  | 'view'
  | 'monolith'
  | 'monolithVolume'
> & {
  /** Роль без права на запись не видит запуск и пересчёт масок КР. */
  readonly canEdit?: boolean;
  /** Панель «Данные с листа» у листа-источника расчётов; нет - лист не источник. */
  readonly sourcePanel?: ReactNode;
};

const HEADING = 'text-micro font-semibold tracking-[0.06em] text-muted uppercase';

interface IFoldProps {
  readonly title: string;
  readonly children: ReactNode;
}

/** Сворачиваемый блок: содержимое остаётся смонтированным и в свёрнутом виде. */
const Fold: FC<IFoldProps> = ({ title, children }) => (
  <details className="flex min-w-0 flex-col gap-[var(--s-2)]">
    <summary
      className={`${HEADING} min-h-[32px] cursor-pointer content-center max-md:min-h-[44px]`}
    >
      {title}
    </summary>
    <div className="min-w-0 pt-[var(--s-3)]">{children}</div>
  </details>
);

/**
 * Просмотр листа: слои и спецификация КР, при наличии DXF — сводка, масштаб, файлы и ход.
 */
export const WorkspaceCadSheetTab: FC<IWorkspaceCadSheetTabProps> = ({
  sheetLabel,
  floorTitle = null,
  job,
  viewLoading,
  viewError,
  view,
  monolith = null,
  monolithVolume = null,
  canEdit = true,
  sourcePanel = null,
}) => {
  const volumeLaunch =
    !monolith && monolithVolume ? (
      <MonolithLaunch {...monolithVolume} title="Маски КР" canEdit={canEdit} />
    ) : null;
  const monolithSpec = monolith ? (
    <>
      <CadMonolithLayers {...monolith} canEdit={canEdit} />
      {monolith.sheet.has_masks ? (
        <CadMonolithSheetSpec
          sheet={monolith.sheet}
          masks={monolith.masks}
          masksLoading={monolith.masksLoading}
          masksError={monolith.masksError}
        />
      ) : (
        // Версия и запуск уже показаны в блоке слоёв, если он есть.
        <CadMonolithPanel
          {...monolith}
          launch={hasMonolithLayers(monolith.sheet) ? null : monolith.launch}
          canEdit={canEdit}
        />
      )}
    </>
  ) : (
    volumeLaunch
  );

  if (job === null) {
    const fromSource = sourcePanel !== null && !monolith?.sheet.has_masks;
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-6)]">
        <div className="flex flex-col gap-[var(--s-3)]" data-testid="workspace-cad-none">
          {sheetLabel !== null && (
            <p className="text-xs text-muted">
              {floorTitle !== null && formatFloorTitle(floorTitle, '') !== '' && (
                <>
                  <span className="text-text" title={formatFloorTitleFull(floorTitle) ?? undefined}>
                    {formatFloorTitle(floorTitle, '')}
                  </span>
                  {' · '}
                </>
              )}
              Лист <span className="text-text">{sheetLabel}</span>
            </p>
          )}
          {monolithSpec}
          {!fromSource && !monolith && (
            <>
              <p className="text-sm">Лист не преобразовывался</p>
              <p className="text-xs text-muted">
                Запустите преобразование: нажмите статус листа вверху справа, результат появится
                здесь.
              </p>
            </>
          )}
        </div>
        {fromSource && (
          <div className="flex min-w-0 flex-col gap-[var(--s-4)]">
            <p className="text-xs text-muted">{SOURCE_SHEET_NOTE}</p>
            {sourcePanel}
          </div>
        )}
      </div>
    );
  }

  const detail = (
    <CadJobDetail
      // Ключ по заданию: попытка, выбранная вручную, не переходит на другое задание.
      key={`${job.revisionId}:${job.jobId}`}
      projectId={job.projectId}
      revisionId={job.revisionId}
      jobId={job.jobId}
      selectedPage={job.page}
      selectedView={job.view}
      onSelectView={job.onSelectView}
    />
  );

  if (!view) {
    return (
      <div className="flex min-w-0 flex-col gap-[var(--s-6)]">
        {monolithSpec}
        {viewLoading && (
          <div className="flex flex-col gap-[var(--s-3)]" role="status" aria-label="Загрузка вида">
            <Skeleton className="h-[20px] w-[60%]" />
            <Skeleton className="h-[16px] w-[80%]" />
          </div>
        )}
        {viewError && (
          <ErrorState
            title="Результат CAD не загружен"
            code={viewError.code}
            description={viewError.text}
          />
        )}
        {detail}
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-[var(--s-6)]">
      {monolithSpec}
      <CadViewHeader diagnostics={view.diagnostics} />
      <CadScaleSection scale={view.diagnostics.scale} />
      <div className="flex min-w-0 flex-col gap-[var(--s-6)]" data-testid="workspace-cad-files">
        {job.detail && (
          <CadResult
            projectId={job.projectId}
            revisionId={job.revisionId}
            job={job.detail}
            // Файлы принадлежат попытке с результатом; без неё - текущей.
            attempt={job.detail.result_attempt ?? job.detail.attempt}
          />
        )}
        <CadFilesSection
          projectId={job.projectId}
          revisionId={job.revisionId}
          jobId={job.jobId}
          diagnostics={view.diagnostics}
        />
      </div>
      <Fold title="Ход преобразования">{detail}</Fold>
    </div>
  );
};

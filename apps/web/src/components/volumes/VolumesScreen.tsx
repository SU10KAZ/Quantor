'use client';

import type { ProjectVolumesRead } from '@quantor/api-client';
import { useSearchParams } from 'next/navigation';
import { useMemo, useState, type FC, type ReactNode } from 'react';

import { ErrorState, SkeletonRows } from '@/components/ui';
import { VorFillLinkDialog } from '@/components/vor-fill/VorFillLinkDialog';
import { useCadVorDocuments, useCadVorLinks, vorErrorText } from '@/lib/cad/vor-queries';
import {
  filterVorFill,
  NO_VOR_FILTERS,
  useVorReadiness,
  type IVorFilters,
} from '@/lib/cad/vor-trace-queries';
import { extractCode } from '@/lib/errors';
import { formatWhen } from '@/lib/format';
import { useHasPermission } from '@/lib/session';
import { useVorFill } from '@/lib/vor-fill/queries';
import { useProjectFloors } from '@/lib/overview/queries';
import { buildingIndex, floorSections } from '@/lib/volumes/floors-model';
import { useComputeVolumes, useProjectVolumes } from '@/lib/volumes/queries';
import { indexVor, primaryAction, volumeSections } from '@/lib/volumes/table-model';

import { TEXT_BUTTON } from './cells';
import { FloorsTable } from './FloorsTable';
import { Lines } from './Lines';
import { findOrigin, originKey, type IOrigin } from './origin';
import { OriginAside, OriginDialog } from './OriginPanel';
import { ReviewLink } from './ReviewLink';
import { useExportDownload } from './useExportDownload';
import type { ILinkTarget } from './VolumeRowDetails';
import { VolumesCalc } from './VolumesCalc';
import { VolumesHeader, type VolumesView } from './VolumesHeader';
import { VolumesTable } from './VolumesTable';
import type { VorState } from './VorCells';
import { VorLinks } from './VorLinks';
import { VorLoadDialog } from './VorLoadDialog';
import { VorReadinessBar } from './VorReadinessBar';
import { VorTraceDrawer, type VorTraceTarget } from './VorTraceDrawer';

// Та же ширина, с которой панель «Откуда» встаёт рядом с таблицей (`xl`).
const WIDE = '(min-width: 1280px)';

const viewOf = (value: string | null | undefined): VolumesView =>
  value === 'floors' || value === 'vor' ? value : 'constructions';

/** Вид живёт в адресе: по ссылке открывается то же, а кнопка «Назад» не листает переключатель. */
const rememberView = (view: VolumesView): void => {
  const url = new URL(window.location.href);
  if (view === 'constructions') url.searchParams.delete('view');
  else url.searchParams.set('view', view);
  window.history.replaceState(null, '', url);
};

const computedText = (volumes: ProjectVolumesRead): string | null =>
  volumes.computed_at === null
    ? null
    : `Листов в своде: ${volumes.sheets_counted}, расчёт ${formatWhen(volumes.computed_at)}`;

/**
 * «Объёмы» проекта (ADR-0067, ADR-0055): принятое и непроверенное врозь, рядом - ВОР Заказчика.
 * Количества и разницу считает сервер. Сохранённый итог показывается сразу, сравнение с ВОР сервер
 * собирает по всем листам, поэтому его колонки приходят позже и со своей ошибкой.
 */
export const VolumesScreen: FC<{ readonly projectId: string }> = ({ projectId }) => {
  const params = useSearchParams();
  const [view, setView] = useState<VolumesView>(() => viewOf(params?.get('view')));
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [originDialog, setOriginDialog] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [target, setTarget] = useState<ILinkTarget | null>(null);
  const [filters, setFilters] = useState<IVorFilters>(NO_VOR_FILTERS);
  const [trace, setTrace] = useState<VorTraceTarget | null>(null);

  const canUpload = useHasPermission('document.upload');
  const volumes = useProjectVolumes(projectId, true);
  const calc = useComputeVolumes(projectId, volumes.data?.job);
  const documents = useCadVorDocuments(projectId, true);
  const document = documents.data?.[0] ?? null;
  const hasVor = documents.data ? document !== null : null;
  const fill = useVorFill(projectId, document !== null || view === 'vor');
  const links = useCadVorLinks(projectId, document !== null);
  const review = useProjectFloors(projectId, true);
  const exported = useExportDownload(projectId);

  const data = volumes.data;
  const computed = data ? data.computed_at !== null : false;
  const index = useMemo(() => (fill.data?.has_vor ? indexVor(fill.data) : null), [fill.data]);
  const buildings = useMemo(() => buildingIndex(review.data?.groups ?? []), [review.data]);
  const sections = useMemo(
    () => (data ? volumeSections(data, index, buildings) : []),
    [data, index, buildings],
  );
  const floors = useMemo(() => floorSections(sections), [sections]);
  // Готовность сервер считает по всему проекту: читается только на вкладке, где она видна.
  const readiness = useVorReadiness(projectId, view === 'vor' && fill.data?.has_vor === true);
  const shown = useMemo(
    () => (fill.data?.has_vor ? filterVorFill(fill.data, filters) : null),
    [fill.data, filters],
  );
  // Выбор хранится ключом: после пересчёта панель показывает новое число, а не прежнее.
  const origin = findOrigin(sections, selectedKey);
  let vorState: VorState | null = null;
  if (hasVor === true) vorState = index !== null ? 'ready' : fill.isError ? 'error' : 'loading';

  const changeView = (next: VolumesView): void => {
    setView(next);
    setSelectedKey(null);
    setOriginDialog(false);
    rememberView(next);
  };
  const select = (next: IOrigin): void => {
    setSelectedKey(originKey(next));
    setOriginDialog(!window.matchMedia(WIDE).matches);
  };
  const reviewCount = review.data?.sheets_review ?? 0;
  const nextReview = review.data?.next_review ?? null;
  const openLinks = (): void => changeView('vor');

  let body: ReactNode = null;
  if (view === 'vor') {
    body = (
      <>
        {fill.data?.has_vor && shown !== null && (
          <VorReadinessBar
            readiness={readiness.data ?? null}
            failed={readiness.isError}
            fill={fill.data}
            shown={shown}
            filters={filters}
            canExport={canUpload}
            exporting={exported.pending}
            onFilters={setFilters}
            onExport={exported.download}
          />
        )}
        <VorLinks
          projectId={projectId}
          fill={fill}
          document={document}
          canEdit={canUpload}
          linksReady={links.data !== undefined}
          onLink={setTarget}
          shown={shown}
          onTrace={setTrace}
        />
      </>
    );
  } else if (volumes.isPending) {
    body = <SkeletonRows rows={6} />;
  } else if (computed && view === 'floors' && review.data === undefined) {
    // Корпус листа известен только из этажей: без них «3 этаж» двух корпусов сложился бы в один.
    body = review.isError ? (
      <ErrorState
        title="Не удалось прочитать этажи"
        code={extractCode(review.error)}
        onRetry={() => void review.refetch()}
      />
    ) : (
      <SkeletonRows rows={6} />
    );
  } else if (computed) {
    body =
      view === 'floors' ? (
        <FloorsTable
          projectId={projectId}
          floors={floors}
          selectedKey={selectedKey}
          onSelect={select}
        />
      ) : (
        <VolumesTable
          projectId={projectId}
          sections={sections}
          vorState={vorState}
          canLink={canUpload && vorState === 'ready' && links.data !== undefined}
          selectedKey={selectedKey}
          onSelect={select}
          onLink={setTarget}
          onOpenLinks={openLinks}
        />
      );
  }

  return (
    <div className="flex min-w-0 flex-1">
      <main className="min-w-0 flex-1 bg-surface px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-8)] md:py-[var(--s-7)]">
        <div className="mx-auto flex w-full max-w-[1120px] flex-col gap-[var(--s-5)]">
          <VolumesHeader
            view={view}
            primary={data ? primaryAction({ computed, hasVor, canUpload }) : null}
            hasVor={hasVor}
            canUpload={canUpload}
            exporting={exported.pending}
            onView={changeView}
            onUpload={() => setUploading(true)}
            onExport={exported.download}
          />

          <div className="flex flex-wrap items-center gap-x-[var(--s-6)] gap-y-[var(--s-2)] text-sm text-muted">
            {data && computed && <span>{computedText(data)}</span>}
            {reviewCount > 0 && nextReview !== null && (
              <ReviewLink projectId={projectId} count={reviewCount} next={nextReview} />
            )}
            {data && computed && view !== 'vor' && (
              <VolumesCalc calc={calc} volumes={data} firstVariant={null} />
            )}
            {exported.file !== null && (
              <a href={exported.file.href} download className={TEXT_BUTTON}>
                Скачать {exported.file.name}
              </a>
            )}
          </div>
          {exported.error !== null && (
            <p role="alert" className="m-0 text-sm text-danger">
              Excel не собран: {vorErrorText(exported.error)}
            </p>
          )}
          {documents.isError && (
            <p role="alert" className="m-0 text-sm text-danger">
              Не удалось узнать, загружен ли ВОР: {vorErrorText(documents.error)}{' '}
              <button
                type="button"
                className={TEXT_BUTTON}
                onClick={() => void documents.refetch()}
              >
                Повторить
              </button>
            </p>
          )}
          {hasVor === false && (
            <p className="m-0 text-sm text-muted">
              {canUpload
                ? 'ВОР Заказчика не загружен: сравнить объёмы не с чем. Excel — это копия ВОР с колонками Quantor, он появится после загрузки'
                : 'ВОР Заказчика не загружен'}
            </p>
          )}
          {!canUpload && hasVor !== null && (
            <p className="m-0 text-sm text-muted">
              Загрузить ВОР, связать позиции и скачать Excel может сотрудник с правом загрузки
              документов
            </p>
          )}
          {vorState === 'error' && view !== 'vor' && (
            <p role="alert" className="m-0 text-sm text-danger">
              Сравнение с ВОР не загрузилось: {vorErrorText(fill.error)}{' '}
              <button type="button" className={TEXT_BUTTON} onClick={() => void fill.refetch()}>
                Повторить
              </button>
            </p>
          )}

          {canUpload && links.isError && links.data === undefined && (
            <p role="alert" className="m-0 text-sm text-danger">
              Связи с ВОР не прочитаны, связать позиции пока нельзя: {vorErrorText(links.error)}{' '}
              <button type="button" className={TEXT_BUTTON} onClick={() => void links.refetch()}>
                Повторить
              </button>
            </p>
          )}

          {data && !computed && view !== 'vor' && (
            <VolumesCalc calc={calc} volumes={data} firstVariant="primary" />
          )}
          {volumes.isError && !data && view !== 'vor' && (
            <ErrorState
              title="Не удалось загрузить объёмы"
              code={extractCode(volumes.error)}
              onRetry={() => void volumes.refetch()}
            />
          )}

          {body}

          {data && computed && view !== 'vor' && (
            <div>
              <Lines title="Не вошло листов" lines={data.skipped_sheets} />
              <Lines title="Предупреждения" lines={data.warnings} />
            </div>
          )}
        </div>
      </main>

      {origin !== null && (
        <>
          <OriginAside projectId={projectId} origin={origin} onClose={() => setSelectedKey(null)} />
          <OriginDialog
            projectId={projectId}
            origin={origin}
            open={originDialog}
            onClose={() => setOriginDialog(false)}
          />
        </>
      )}
      <VorLoadDialog
        projectId={projectId}
        open={uploading}
        current={documents.data ?? []}
        onClose={() => setUploading(false)}
        onOpenLinks={openLinks}
      />
      {trace !== null && (
        <VorTraceDrawer
          key={trace.kind === 'item' ? trace.id : trace.groupKey}
          projectId={projectId}
          target={trace}
          open
          onClose={() => setTrace(null)}
        />
      )}
      {/* Без прочитанных связей окно не открывается: «Сохранить» заменяет их все. */}
      {target !== null && document !== null && links.data !== undefined && (
        <VorFillLinkDialog
          key={target.groupKey}
          projectId={projectId}
          documentId={document.id}
          groupKey={target.groupKey}
          title={target.title}
          linked={links.data
            .filter((link) => link.group_key === target.groupKey)
            .map((link) => link.item)}
          onClose={() => setTarget(null)}
        />
      )}
    </div>
  );
};

'use client';

import { useEffect, useRef, useState, type FC, type ReactNode } from 'react';

import { CadJobList } from '@/components/cad/CadJobList';
import { CadMepPanel } from '@/components/cad/mep/CadMepPanel';
import { CadRisersPanel } from '@/components/cad/risers/CadRisersPanel';
import { RoofPanel } from '@/components/cad/roof/RoofPanel';
import { CadLayersPanel } from '@/components/cad/viewer/CadLayersPanel';
import { CadRemarksPanel } from '@/components/cad/viewer/CadRemarksPanel';
import { CadSidePanel, type ICadSideTab } from '@/components/cad/viewer/CadSidePanel';
import { CadZonesPanel } from '@/components/cad/viewer/CadZonesPanel';
import { CadZonesQuality } from '@/components/cad/viewer/CadZonesQuality';
import type { IWorkspaceCadWet } from '@/components/cad/wet/types';
import { WetPanel } from '@/components/cad/wet/WetPanel';
import { Button, SkeletonRows } from '@/components/ui';

import { CadFacadesPanel } from './CadFacadesPanel';
import { CadMonolithPanel } from './CadMonolithPanel';
import { CadSectionsPanel } from './CadSectionsPanel';
import { CadStylePanel } from './CadStylePanel';
import { CadDraftsContext, type CadDrafts } from './cad-drafts';
import { closeMaskReview, sideTabOrder } from './cad-edit-mode';
import { CadUpdateBanner } from './CadUpdateBanner';
import { ConstructionCard } from './ConstructionCard';
import { ConstructionsPanel } from './ConstructionsPanel';
import { SheetSummary } from './SheetSummary';
import type { IWorkspaceCadLeftProps, IWorkspaceCadSideProps } from './types';
import { WorkspaceCadSheetTab } from './WorkspaceCadSheetTab';
import { ZoneContourTools } from './ZoneContourTools';

/** История ревизии открывается из окна обработки. */
export interface IWorkspaceCadSideJobs {
  readonly jobs?: Pick<
    IWorkspaceCadLeftProps,
    'projectId' | 'revisionId' | 'selectedJobId' | 'onSelectJob'
  > | null;
}

/** Раздел «Мокрые помещения» (ADR-0072); `null` или нет - раздела нет. */
export interface IWorkspaceCadSideWet {
  readonly wet?: IWorkspaceCadWet | null;
}

/** Флаг `cad.facades_v2` (ADR-0082): без него вкладки «Фасады» нет, даже если данные переданы. */
export interface IWorkspaceCadSideFacades {
  readonly facadesV2?: boolean;
}

/** Управление открытым разделом снаружи: страница открывает раздел по действию окна «Обработка». */
export interface IWorkspaceCadSidePipeline {
  /** Открытый раздел, которым владеет страница; нет - раздел хранится в панели. */
  readonly sideTab?: string | null;
  readonly onSideTabChange?: (id: string) => void;
}

/** Режим листа для правой панели: страница владеет им вместе с открытым разделом. */
export interface IWorkspaceCadSideEdit {
  /** Идёт правка: разделы и формы правки на экране. */
  readonly editing: boolean;
  /** На листе есть что править, и роль это может. */
  readonly available: boolean;
  /** Роль без права на правку: действий проверки и одобрения у неё нет. */
  readonly reader: boolean;
  /** Править здесь нельзя - нет права или узкий экран: зоны и трассы видны в проверке без правки. */
  readonly viewing: boolean;
  /** Конструкция, у которой нажали «Исправить»: форма параметров открыта сразу. */
  readonly formFor: string | null;
  /** Раздел правки, открытый в проверке ссылкой на группу: виден без правки. */
  readonly linked: string | null;
  /** Меняется при отказе от несохранённого: формы начинаются заново. */
  readonly session: number;
  readonly drafts: CadDrafts | null;
}

interface IWorkspaceCadSideMode {
  /** Нет - лист только проверяют. */
  readonly edit?: IWorkspaceCadSideEdit;
}

/** Лист-источник расчётов: его данные показываются вместо приглашения преобразовать. */
export interface IWorkspaceCadSideSource {
  readonly sourcePanel?: ReactNode;
}

const REVIEW_ONLY: IWorkspaceCadSideEdit = {
  editing: false,
  available: false,
  reader: false,
  viewing: false,
  formFor: null,
  linked: null,
  session: 0,
  drafts: null,
};

const HINT = 'p-[var(--s-5)] text-xs text-muted';

/**
 * У листа КР проверка и просмотр занимают ту же область, что и остальные разделы CAD.
 * «Просмотр» заменяет «Лист», сохраняя его id для переходов из других частей портала.
 * Инструменты всего документа монтируются только по явному запросу из «Обработки листа».
 * Состав разделов зависит от режима (`CAD_SIDE_TABS`); разделы другого режима скрыты, но живы.
 */
export const WorkspaceCadSide: FC<
  IWorkspaceCadSideProps &
    IWorkspaceCadSideWet &
    IWorkspaceCadSideFacades &
    IWorkspaceCadSideJobs &
    IWorkspaceCadSidePipeline &
    IWorkspaceCadSideMode &
    IWorkspaceCadSideSource
> = ({
  state,
  sheetLabel,
  floorTitle = null,
  loadError,
  onRetry,
  job,
  update = null,
  viewLoading,
  viewError,
  view,
  zones = null,
  constructions = null,
  constructionCard = null,
  roof = null,
  wet = null,
  finishes = null,
  sections = null,
  facades = null,
  facadesV2 = false,
  style = null,
  monolith = null,
  monolithVolume = null,
  jobs = null,
  sideTab: sideTabProp = null,
  onSideTabChange,
  edit: pageEdit,
  sourcePanel = null,
}) => {
  const [innerTab, setInnerTab] = useState<string | null>(null);
  const isSectionPage = sections?.isSectionPage ?? false;
  const edit = pageEdit ?? REVIEW_ONLY;
  const { editing, session } = edit;
  const readOnly = (id: string) => edit.viewing || edit.linked === id;
  // Режимом и разделом владеет страница - своего выбора у панели нет: он был бы из другого режима.
  const wantedTab = sideTabProp ?? (pageEdit ? null : innerTab);
  const shownView = state !== 'none' && job !== null ? view : null;
  const setSideTab = (id: string) => {
    if (id !== 'review') closeMaskReview(monolith);
    setInnerTab(id);
    onSideTabChange?.(id);
  };

  // Если проверку открыли вручную, после подтверждения сервером возвращаемся к просмотру.
  // Смена листа или отказ сохранения не должны переключать выбранный раздел.
  const maskSheet = monolith?.sheet;
  const previousMask = useRef(maskSheet);
  useEffect(() => {
    const previous = previousMask.current;
    previousMask.current = maskSheet;
    if (
      wantedTab === 'review' &&
      !monolith?.review &&
      maskSheet?.mask_status === 'approved' &&
      previous?.id === maskSheet.id &&
      previous.mask_status !== 'approved'
    ) {
      setInnerTab('job');
      onSideTabChange?.('job');
    }
  }, [maskSheet, wantedTab, onSideTabChange, monolith?.review]);

  // Переход на страницу-разрез (ссылка из «Трасс») открывает «Разрезы», даже если раздел выбирали.
  const sectionsPage = sections?.pageIndex ?? null;
  const [prevPage, setPrevPage] = useState(sectionsPage);
  if (prevPage !== sectionsPage) {
    setPrevPage(sectionsPage);
    if (isSectionPage) setInnerTab('sections');
  }
  const prevPageRef = useRef(sectionsPage);
  useEffect(() => {
    if (prevPageRef.current === sectionsPage) return;
    prevPageRef.current = sectionsPage;
    // Раздел, которым владеет страница, переключаем её же колбэком.
    if (isSectionPage) onSideTabChange?.('sections');
  }, [sectionsPage, isSectionPage, onSideTabChange]);

  if (state === 'no-sheet') return <p className={HINT}>Лист не выбран.</p>;

  if (state === 'loading') {
    return (
      <div className="p-[var(--s-5)]" role="status" aria-label="Загрузка заданий листа">
        <SkeletonRows rows={3} />
      </div>
    );
  }

  if (state === 'error') {
    return (
      <div
        role="alert"
        className="flex flex-col gap-[var(--s-3)] p-[var(--s-5)] text-xs text-danger"
      >
        <span>Не удалось загрузить задания листа. {loadError}</span>
        <Button compact onClick={onRetry} className="self-start max-md:h-[44px]">
          Повторить
        </Button>
      </div>
    );
  }

  // Что есть на листе; порядок и принадлежность режиму - в `CAD_SIDE_TABS`.
  const present: Readonly<Record<string, boolean>> = {
    style: wantedTab === 'style' && style !== null,
    jobs: wantedTab === 'jobs' && jobs !== null,
    // «Разрезы» работают по PDF ревизии и не требуют преобразования листа в CAD; они есть только у
    // страницы-разреза. С планов разрезы открывают из запуска трасс.
    sections: isSectionPage,
    review: monolith?.sheet.has_masks === true,
    job: true,
    // Пока считать нечего, итога нет: раздел появляется вместе с посчитанными конструкциями.
    summary: shownView !== null && !!constructions?.data,
    layers: shownView !== null,
    // У листа КР зон нет: читателю раздел был бы пустым.
    zones: zones !== null && (edit.available || (edit.viewing && !monolith)),
    constructions: shownView !== null && constructions !== null,
    roof: shownView !== null && roof !== null,
    wet: shownView !== null && wet !== null,
    mep: shownView?.mep != null && (edit.available || edit.viewing),
    // Фасады разбирают по PDF ревизии: преобразование листа в CAD им, как и разрезам, не нужно.
    facades: facadesV2 && facades !== null,
    remarks: shownView !== null && !monolith?.review,
  };
  const idsOf = (mode: 'review' | 'edit') =>
    sideTabOrder(mode, monolith !== null, edit.viewing, edit.linked).filter((id) => present[id]);
  const shownIds = idsOf(editing ? 'edit' : 'review');
  const needsReview = present.review && maskSheet?.mask_status !== 'approved';
  const reviewDefault = present.sections
    ? 'sections'
    : needsReview
      ? 'review'
      : monolith || !shownView
        ? 'job'
        : present.summary
          ? 'summary'
          : 'layers';
  const sideTab =
    wantedTab && shownIds.includes(wantedTab)
      ? wantedTab
      : editing
        ? (shownIds[0] ?? null)
        : reviewDefault;

  // Авторазметка - запись: роли без права на правку её не предлагаем.
  const zonesReadOnly = readOnly('zones');
  const autoZones = zonesReadOnly ? null : (zones?.autoZones ?? null);
  const zonesTab: ICadSideTab | null = zones
    ? {
        id: 'zones',
        label: 'Зоны',
        content: (
          <div className="flex min-w-0 flex-col gap-[var(--s-4)]">
            {finishes && finishes.revisionId !== null && finishes.pageIndex !== null && (
              <CadZonesQuality
                projectId={finishes.projectId}
                revisionId={finishes.revisionId}
                pageIndex={finishes.pageIndex}
                load={finishes.load && sideTab === 'zones'}
                zones={zones.zones}
                activeId={zones.activeId}
                onActivate={zones.onActivate}
                recreate={autoZones}
                canEdit={!zonesReadOnly}
              />
            )}
            {!zonesReadOnly && <ZoneContourTools zones={zones} />}
            <CadZonesPanel
              key={session}
              {...zones}
              autoZones={autoZones}
              canEdit={!zonesReadOnly}
            />
          </div>
        ),
      }
    : null;

  const sheetTab: ICadSideTab = {
    id: 'job',
    label: monolith ? 'Просмотр' : 'Лист',
    content: (
      <WorkspaceCadSheetTab
        sheetLabel={sheetLabel}
        floorTitle={floorTitle}
        job={state === 'none' ? null : job}
        sourcePanel={sourcePanel}
        viewLoading={viewLoading}
        viewError={viewError}
        view={shownView}
        monolith={monolith}
        monolithVolume={monolithVolume}
        canEdit={!edit.reader}
      />
    ),
  };

  const contents: readonly (ICadSideTab | null | undefined | false)[] = [
    style && {
      id: 'style',
      label: 'Профиль оформления',
      content: <CadStylePanel {...style} />,
    },
    jobs && {
      id: 'jobs',
      label: 'Задания документа',
      content: (
        <CadJobList
          key={jobs.revisionId}
          projectId={jobs.projectId}
          revisionId={jobs.revisionId}
          selectedJobId={jobs.selectedJobId}
          onSelect={(id) => {
            jobs.onSelectJob(id);
            setSideTab('job');
          }}
        />
      ),
    },
    sections && { id: 'sections', label: 'Разрезы', content: <CadSectionsPanel {...sections} /> },
    monolith && {
      id: 'review',
      label: 'Проверка',
      content: <CadMonolithPanel {...monolith} sheetLabel={sheetLabel} canEdit={!edit.reader} />,
    },
    sheetTab,
    constructions?.data && {
      id: 'summary',
      label: 'Итог',
      content: (
        <SheetSummary
          data={constructions.data}
          activeGroup={constructions.activeGroup}
          onSelectGroup={constructions.onSelectGroup}
        />
      ),
    },
    shownView && {
      id: 'layers',
      label: 'Слои',
      content: <CadLayersPanel {...shownView.layers} />,
    },
    zonesTab,
    constructions && {
      id: 'constructions',
      label: 'Конструкции',
      content: (
        <ConstructionsPanel
          {...constructions}
          editing={editing}
          canEdit={edit.available}
          session={session}
        />
      ),
    },
    roof && {
      id: 'roof',
      label: 'Кровля',
      // Свой экземпляр на каждый вид: ошибка и подтверждение другого листа не переносятся.
      content: (
        <RoofPanel
          key={`${roof.params.revisionId}:${roof.params.jobId}:${roof.params.pageIndex}:${roof.params.view}`}
          {...roof}
        />
      ),
    },
    wet && {
      id: 'wet',
      label: 'Мокрые помещения',
      // Свой экземпляр на каждый вид: ошибка и начатый ввод другого листа не переносятся.
      content: (
        <WetPanel
          key={`${wet.params.revisionId}:${wet.params.jobId}:${wet.params.pageIndex}:${wet.params.view}`}
          {...wet}
        />
      ),
    },
    shownView?.mep && {
      id: 'mep',
      label: 'Трассы',
      content: (
        <CadMepPanel
          {...shownView.mep}
          canEdit={!readOnly('mep')}
          // Реестр стояков по ИОС - вход построения трасс (ADR-0041).
          risers={
            <CadRisersPanel
              key={session}
              parent={shownView.mep.parent}
              canEdit={!readOnly('mep')}
            />
          }
        />
      ),
    },
    facades && {
      id: 'facades',
      label: 'Фасады',
      // Только открытым: смонтированный раздел рисует разметку на листе и считает ведомость.
      content:
        sideTab === 'facades' ? <CadFacadesPanel {...facades} canEdit={!edit.reader} /> : null,
    },
    shownView && {
      id: 'remarks',
      label: 'Замечания',
      content: shownView.remarks ? <CadRemarksPanel {...shownView.remarks} /> : null,
    },
  ];
  const tabsOf = (ids: readonly string[]): readonly ICadSideTab[] =>
    ids.flatMap((id) => contents.find((tab) => tab && tab.id === id) || []);
  const tabs = tabsOf(shownIds);
  // Разделы другого режима остаются смонтированными: черновик замечания и поля трасс ждут возвращения.
  const background = tabsOf(
    idsOf(editing ? 'review' : 'edit').filter((id) => !shownIds.includes(id)),
  );

  return (
    <CadDraftsContext value={edit.drafts}>
      {update && <CadUpdateBanner update={update} />}
      {/* Выбор показывает карточка над чертежом; в правке здесь его параметры и принятие. */}
      {constructionCard && editing && (
        <ConstructionCard
          key={`${constructionCard.construction.id}:${session}`}
          {...constructionCard}
          canEdit={!edit.reader}
          formOpen={edit.formFor === constructionCard.construction.id}
        />
      )}
      {tabs.length === 1 && !job && background.length === 0 ? (
        <div className="min-h-0 overflow-auto p-[var(--s-5)]">{sheetTab.content}</div>
      ) : (
        // Высота снизу: карточка конструкции не должна сжать разделы до полоски.
        <div className="flex min-h-[240px] flex-1 flex-col">
          <CadSidePanel
            label="Панель листа"
            tabs={tabs}
            background={background}
            active={sideTab ?? undefined}
            onActiveChange={setSideTab}
          />
        </div>
      )}
    </CadDraftsContext>
  );
};

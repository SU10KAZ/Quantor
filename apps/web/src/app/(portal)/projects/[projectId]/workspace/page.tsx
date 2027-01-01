'use client';

import { Suspense, use } from 'react';

import { DeleteMeasurementDialog } from '@/components/workspace/DeleteMeasurementDialog';
import { openablePanels } from '@/components/workspace/cad/WorkspaceCadPipeline';
import { useSheetGuide } from '@/components/workspace/sheet-frame/useSheetGuide';
import { SheetCanvas } from '@/components/workspace/sheet-frame/SheetCanvas';
import { SheetDecision } from '@/components/workspace/sheet-frame/SheetDecision';
import { SheetHeader } from '@/components/workspace/sheet-frame/SheetHeader';
import { SheetLeft } from '@/components/workspace/sheet-frame/SheetLeft';
import { SheetPhoneBar } from '@/components/workspace/sheet-frame/SheetPhone';
import { SheetRevoke } from '@/components/workspace/sheet-frame/SheetRevoke';
import { SheetSide } from '@/components/workspace/sheet-frame/SheetSide';
import { SheetStrip } from '@/components/workspace/sheet-frame/SheetStrip';
import {
  SheetSourceSwitch,
  SheetViewSwitch,
} from '@/components/workspace/sheet-frame/SheetViewSwitch';
import { StripTools } from '@/components/workspace/sheet-frame/StripTools';
import { CanvasOverlay } from '@/components/workspace/sheet-frame/CanvasOverlay';
import { ViewportArea } from '@/components/workspace/sheet-frame/ViewportArea';
import { drawingScaleOf } from '@/components/workspace/sheet-frame/drawing-scale';
import { sheetLabel, viewportSize } from '@/components/workspace/sheet-frame/regions';
import { sheetMenuItems } from '@/components/workspace/sheet-frame/sheet-menu-items';
import { leftTabsOf, sheetTabsOf } from '@/components/workspace/sheet-frame/sheet-pages';
import { useSheetScreen } from '@/components/workspace/sheet-frame/useSheetScreen';
import { SheetCards } from '@/components/workspace/sheet/SheetCards';
import { reviewProgress } from '@/components/workspace/SheetList';
import { SourceSheetPanel } from '@/components/workspace/sources/SourceSheetPanel';
import { WorkspaceShell } from '@/components/workspace/WorkspaceShell';
import { hasRunningStep } from '@/lib/cad/pipeline';
import { REGIONS_FORMS, countOf, revisionTitle } from '@/lib/format';

/** Ревизия, лист и выбранная область остаются в адресе. */
interface IPageProps {
  params: Promise<{ projectId: string }>;
}

const WorkspacePage = ({ params }: IPageProps) => {
  const { projectId } = use(params);
  const screen = useSheetScreen(projectId);
  const {
    activatePointerTool,
    activateTab,
    activePosition,
    activeTab,
    activeTool,
    approval,
    backend,
    cad,
    cadMode,
    cadOn,
    calibration,
    camera,
    canCalibrate,
    canMeasure,
    closeTab,
    compact,
    content,
    control,
    counts,
    decision,
    editControls,
    errorCode,
    facadesV2,
    floor3d,
    heading,
    hiddenTypes,
    list,
    listOpen,
    loading,
    look,
    marking,
    mask,
    masksShown,
    measure,
    measuring,
    mode,
    openSheet,
    openTabs,
    openedDocument,
    overlayRegions,
    overlayVisible,
    pageIndex,
    pages,
    panel,
    phone,
    pipeline,
    planCovered,
    problemAnchor,
    process,
    project,
    region,
    regionSearch,
    regions,
    remark,
    renderError,
    revision,
    revisionId,
    searchParams,
    section,
    selectedRegionId,
    setCompactPane,
    setLeftTab,
    setLook,
    setMasksShown,
    setProblemAnchor,
    setQuery,
    setRegionSearch,
    setRenderError,
    setTool,
    setZoomPercent,
    sheet,
    sheetId,
    showSources,
    shown,
    sideTab,
    sources,
    takeoff,
    toggleOverlay,
    toggleType,
    tools,
    viewportSheet,
    zonesWithAuto,
    zoomPercent,
  } = screen;
  const {
    guided,
    footer,
    header: guideHeader,
    guideTools,
    view: guideView,
    onAction,
  } = useSheetGuide(screen, projectId);
  const decisionBar = (
    <SheetDecision
      {...decision}
      onAction={onAction}
      wide={phone}
      revoke={
        decision.revocable ? (
          <SheetRevoke
            mask={approval?.byMask ? (mask ?? null) : null}
            mep={cad.side.view?.mep ?? null}
          />
        ) : null
      }
    />
  );

  // Рядом с открытой панелью сводка листа лишняя, а выбранное показать больше негде. В правке его
  // показывает сама панель.
  const selected =
    (cad.side.constructionCard ?? null) !== null || Boolean(cad.side.monolith?.focusId);
  const cardShown = !editControls.editing && (panel.hidden || selected);
  const cards = (placement: 'float' | 'below3d' | 'sheet') =>
    shown && !measuring.on ? (
      <SheetCards
        cad={cad}
        placement={placement}
        status={heading.status}
        oldRun={heading.oldRun}
        section={section}
        canRemark={remark.allowed}
        onFix={(id) =>
          id === 'review'
            ? panel.openReview('review')
            : editControls.openEdit(id ?? null, cad.side.constructionCard?.construction.id ?? null)
        }
        onRemark={remark.fromCard}
      />
    ) : null;

  const fitPage = () => viewportSheet && camera.fitPage(viewportSheet, viewportSize());
  const strip = (
    <SheetStrip
      phone={phone}
      zoomPercent={zoomPercent}
      onZoomOut={() => camera.zoomOut(viewportSize())}
      onZoomIn={() => camera.zoomIn(viewportSize())}
      onFit={() => void fitPage()}
      onPanEnd={activeTool === 'pan' ? () => setTool('pointer') : null}
      planHidden={planCovered}
      measuring={
        control
          ? null
          : {
              ...measuring,
              tools: (
                <StripTools
                  pointer={activeTool === 'pointer' && measure.toolMode === 'select'}
                  onPointer={activatePointerTool}
                  measure={canMeasure ? measure : null}
                  hint={takeoff.hint}
                  // Пока строка заводится, вторая кнопка завела бы вторую строку.
                  disabled={!sheetId || !takeoff.enabled || measure.creating}
                  onDraw={() => setLeftTab('takeoff')}
                />
              ),
            }
      }
      edit={editControls.toggle}
      onShowPanel={editControls.editing && panel.hidden ? panel.show : null}
      scale={drawingScaleOf(
        calibration.current?.mm_per_pt ?? null,
        cad.side.view && cad.side.view.diagnostics.page_index === sheet?.page_index
          ? cad.side.view.diagnostics.scale
          : null,
      )}
      calibrating={
        canCalibrate && !control
          ? {
              on: activeTool === 'scale',
              blocked: takeoff.hint ?? (sheetId ? null : 'Лист не выбран'),
              onToggle: calibration.toggle,
            }
          : null
      }
    />
  );

  // Одна панель «Данные с листа» на оба режима: в CAD она заменяет приглашение посчитать лист.
  const sourceSheetPanel = sources.active ? (
    <SourceSheetPanel
      projectId={projectId}
      panel={sources.panel}
      // Без флага `cad.export` страницы здания нет - ссылки на 3D вели бы в никуда.
      views={cadOn ? sources.sheet?.views : undefined}
    />
  ) : null;

  const progress = reviewProgress(list);
  const failure = renderError ?? errorCode ?? null;
  const scene3d = floor3d && {
    on: floor3d.mode !== 'plan',
    onToggle: () => floor3d.onModeChange(floor3d.mode === 'plan' ? '3d' : 'plan'),
  };

  return (
    <>
      <WorkspaceShell
        guided={guided}
        guideHeader={guideHeader}
        header={
          <SheetHeader
            project={{ id: projectId, name: project.data?.name }}
            sheetsHref={`/projects/${projectId}/workspace?${searchParams.toString()}`}
            phone={phone}
            compact={compact}
            tabs={{
              tabs: sheetTabsOf(list, openTabs),
              active: activePosition,
              onActivate: activateTab,
              onClose: closeTab,
            }}
            row={{
              heading,
              views:
                shown && cad.bar && cad.bar.view !== null && cad.bar.views.length > 1
                  ? {
                      items: cad.bar.views,
                      value: cad.bar.view,
                      onChange: cad.bar.onViewChange,
                    }
                  : null,
              switcher: floor3d ? <SheetViewSwitch floor3d={floor3d} /> : null,
              remark: remark.button,
              decision: phone ? null : decisionBar,
            }}
            notes={{
              notes: [
                ...decision.notes,
                ...(shown ? (cad.bar?.notices ?? []) : []),
                ...(measure.error ? [{ tone: 'alert' as const, text: measure.error }] : []),
              ],
              approval,
              closes: decision.closes,
            }}
            menu={(openProcessing) => ({
              ...sheetMenuItems({
                phone,
                processing: cadOn ? { note: process.detail, onOpen: openProcessing } : null,
                onDetails: panel.show,
                recognition: {
                  on: overlayVisible,
                  note: regions.data
                    ? `${countOf(regions.data.total, REGIONS_FORMS)} на листе`
                    : null,
                  onToggle: () => {
                    toggleOverlay();
                    setLeftTab(overlayVisible ? 'documents' : 'recognition');
                  },
                },
                onFiles: cadOn ? () => panel.open('job') : null,
                remark:
                  remark.button && remark.button.blocked === null
                    ? {
                        label: remark.button.marking ? 'Отменить отметку' : 'Замечание',
                        onClick: remark.button.onClick,
                      }
                    : null,
                measuring:
                  takeoff.enabled && !measuring.on && !control
                    ? { label: 'Обмеры на листе', onStart: measuring.onStart }
                    : null,
                beside: floor3d && {
                  on: floor3d.mode === 'split',
                  onToggle: () => floor3d.onModeChange(floor3d.mode === 'split' ? 'plan' : 'split'),
                },
                onFit: () => void fitPage(),
                onFitWidth: () => viewportSheet && camera.fitWidth(viewportSheet, viewportSize()),
                pan: compact
                  ? null
                  : {
                      on: activeTool === 'pan',
                      onToggle: () => setTool(activeTool === 'pan' ? 'pointer' : 'pan'),
                    },
              }),
              pdfHref: content.data?.url ?? null,
              look: {
                look,
                onChange: setLook,
                masks: masksShown,
                differences: control !== null,
                overlays: control !== null || cad.painter !== null,
                lens: !compact,
              },
              facts: [
                openedDocument.data?.display_name ?? revision.data?.source_filename ?? null,
                revision.data ? `Версия файла: ${revisionTitle(revision.data)}` : null,
                progress.total > 0 ? `Проверено ${progress.done} из ${progress.total}` : null,
              ].filter((fact) => fact !== null),
            })}
            processing={
              cadOn
                ? {
                    pipeline,
                    convert: cad.side.convert,
                    openablePanels: openablePanels(cad),
                    detail: process.detail,
                    volumeOnly: process.volumeOnly,
                    onOpenPanel: panel.open,
                    canEdit: cadMode.canEdit,
                  }
                : null
            }
            problemAnchor={problemAnchor}
            onProblemClose={() => setProblemAnchor(null)}
          />
        }
        leftTitle={measuring.on ? 'Обмеры листа' : `Листы, ${pages.length}`}
        left={
          <SheetLeft
            tabs={leftTabsOf(takeoff, overlayVisible, measuring.on)}
            active={activeTab}
            list={{
              pages: list,
              activeIndex: pageIndex,
              section,
              onSelect: (index, newTab) => {
                openSheet(index, newTab);
                // Список лежит поверх чертежа: выбранный лист иначе не увидеть.
                setCompactPane(null);
              },
            }}
            recognition={{
              counts,
              hiddenTypes,
              onToggleType: toggleType,
              regions: regions.data?.items ?? [],
              search: regionSearch,
              onSearch: setRegionSearch,
              selectedId: selectedRegionId,
              onSelect: (id) => setQuery({ region: id }),
            }}
            takeoff={{
              exportHref: measure.exportHref,
              items: measure.items,
              activeItemId: measure.activeItemId,
              counts: measure.counts,
              totals: measure.totalByItem,
              canEdit: canMeasure,
              pending: measure.creating,
              onSelect: measure.selectItem,
              onRename: measure.renameItem,
              onCreate: measure.createItem,
              onArchive: measure.archiveItem,
            }}
          />
        }
        center={
          <ViewportArea
            revisionId={revisionId}
            failure={failure}
            loading={loading || content.isPending}
            contentError={content.isError}
            projectId={projectId}
            onRetry={() => void content.refetch()}
            top={control?.top ?? null}
          >
            <SheetCanvas
              guided={guided}
              guideTools={guideTools}
              guideView={guideView}
              projectId={projectId}
              revisionId={revisionId}
              backend={backend}
              page={viewportSheet}
              camera={camera}
              mode={mode}
              compact={compact}
              tool={activeTool}
              cad={cad}
              sourcePainter={guided ? null : sources.painter}
              // Во время рисования обмера щелчок ставит вершину, а не выбирает отметку.
              sourcePicker={
                !guided && (activeTab !== 'takeoff' || measure.toolMode === 'select')
                  ? sources.picker
                  : null
              }
              control={control}
              regions={overlayRegions}
              hiddenTypes={hiddenTypes}
              regionsShown={!guided && overlayVisible}
              selectedRegionId={selectedRegionId}
              onSelectRegion={(id) => setQuery({ region: id })}
              measurements={measure.overlay}
              tools={!control && activeTab === 'takeoff' ? tools : null}
              calibration={calibration}
              canCalibrate={canCalibrate && sheetId !== null}
              scanning={!editControls.editing && hasRunningStep(pipeline.steps)}
              marking={marking}
              onZoomChange={setZoomPercent}
              onError={setRenderError}
              look={look}
              onMasksChange={setMasksShown}
              overlay={
                !guided &&
                viewportSheet && (
                  <CanvasOverlay strip={strip} over3d={planCovered}>
                    {phone || cad.beside || !cardShown ? null : cards('float')}
                  </CanvasOverlay>
                )
              }
              sceneTools={guided ? null : <SheetSourceSwitch floor3d={floor3d} />}
              sceneFooter={guided || phone || !cardShown ? null : cards('below3d')}
            />
          </ViewportArea>
        }
        rightTitle={
          control
            ? 'Сверка этажа'
            : measuring.on
              ? 'Свойства измерения'
              : editControls.editing
                ? 'Исправление'
                : mode === 'cad'
                  ? // На телефоне то же слово сразу под заголовком - на вкладке.
                    phone && cad.side.monolith
                    ? null
                    : 'Проверка'
                  : showSources
                    ? 'Данные с листа'
                    : 'Свойства блока'
        }
        right={
          <SheetSide
            control={control}
            cad={
              mode === 'cad'
                ? {
                    ...cad.side,
                    zones: zonesWithAuto,
                    jobs: cad.left,
                    facadesV2,
                    sideTab,
                    onSideTabChange: editControls.onSideTabChange,
                    edit: editControls.side,
                    sourcePanel: sourceSheetPanel,
                  }
                : null
            }
            measuring={activeTab === 'takeoff'}
            takeoff={measure}
            calibration={calibration}
            canMeasure={canMeasure}
            pageLabel={sheet?.page_label ?? null}
            region={region}
            regionPlace={sheetLabel(sheet, pages.length)}
            onCloseRegion={() => setQuery({ region: null })}
            sources={showSources ? sourceSheetPanel : null}
          />
        }
        onCloseRight={panel.close}
        footer={
          guided ? (
            footer
          ) : phone ? (
            <>
              {panel.hidden && cards('sheet')}
              <div className="px-[var(--s-4)] pt-[var(--s-4)] empty:hidden">{decisionBar}</div>
              <SheetPhoneBar
                position={activePosition}
                total={pages.length}
                listOpen={listOpen}
                onList={() => setCompactPane(listOpen ? null : 'left')}
                onPrevious={() => openSheet(pageIndex - 1)}
                onNext={() => openSheet(pageIndex + 1)}
                scene={scene3d}
                onDone={measuring.on ? { label: 'Готово', onClick: measuring.onDone } : null}
              />
            </>
          ) : null
        }
      />
      <DeleteMeasurementDialog
        open={measure.deletion.id !== null}
        busy={measure.deletion.busy}
        onClose={measure.deletion.cancel}
        onConfirm={measure.deletion.confirm}
      />
    </>
  );
};

const WorkspaceRoute = ({ params }: IPageProps) => (
  <Suspense fallback={null}>
    <WorkspacePage params={params} />
  </Suspense>
);

export default WorkspaceRoute;

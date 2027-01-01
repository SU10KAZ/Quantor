'use client';

import type { FC, ReactNode } from 'react';

import { CadTenderPicker, type ICadTenderPicker } from '@/components/cad/tender/CadTenderPicker';
import { CadRemarkCapture } from '@/components/cad/viewer/CadRemarkCapture';
import { CadStyleCapture } from '@/components/cad/viewer/CadStyleCapture';
import { CadZoneCapture } from '@/components/cad/viewer/CadZoneCapture';
import { CadZoneEdit } from '@/components/cad/viewer/CadZoneEdit';
import { CadZoneSplit } from '@/components/cad/viewer/CadZoneSplit';
import {
  DrawingViewport,
  type IDrawingLook,
  type ViewportSheet,
  type ViewportTool,
} from '@/components/viewer/DrawingViewport';
import { CanvasPanes } from '@/components/workspace/cad/CanvasPanes';
import { CadConstructionPicker } from '@/components/workspace/cad/CadConstructionPicker';
import type { useFloorCheck } from '@/components/workspace/cad/FloorCheck';
import { CadFloor3dOverlay } from '@/components/workspace/cad/floor3d/CadFloor3dOverlay';
import { MaskSheet3dLazy } from '@/components/workspace/cad/floor3d/MaskSheet3dLazy';
import { MaskFramePopover } from '@/components/workspace/cad/MaskFramePopover';
import type { IWorkspaceCad } from '@/components/workspace/cad/useWorkspaceCad';
import { ScaleDialog } from '@/components/workspace/ScaleDialog';
import { ScanBeam } from '@/components/workspace/ScanBeam';
import { DEFAULT_MONOLITH_VISIBLE_LAYERS } from '@/lib/cad/monolith-painter';
import type { RenderBackend } from '@/lib/viewer/backend';
import type { Camera } from '@/lib/viewer/camera';
import type { OverlayRegion } from '@/lib/viewer/overlay';
import type { OverlayMeasurement } from '@/lib/viewer/measurement-overlay';
import type { ToolController } from '@/lib/viewer/tool-controller';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';
import type { WorkspaceMode } from '@/store/workspace';

import { CaptureHint } from './CaptureHint';
import type { SheetCalibration } from './useScaleCalibration';

export type SheetControl = ReturnType<typeof useFloorCheck>;

interface ISheetCanvasProps {
  readonly guided?: boolean;
  readonly guideTools?: HTMLElement | null;
  readonly guideView?: 'plan' | 'split' | '3d';
  readonly projectId: string;
  readonly revisionId: string | null;
  readonly backend: RenderBackend | null;
  readonly page: ViewportSheet | null;
  readonly camera: Camera;
  readonly mode: WorkspaceMode;
  readonly compact: boolean;
  readonly tool: ViewportTool;
  readonly cad: IWorkspaceCad;
  /** Отметки и сети расчётов листа-источника: показываются, пока нет наложения CAD. */
  readonly sourcePainter: LayerPainter | null;
  readonly sourcePicker: ICadTenderPicker | null;
  /** Сверка этажа: пока она открыта, холст и панель заняты ею. */
  readonly control: SheetControl;
  readonly regions: readonly OverlayRegion[];
  readonly hiddenTypes: ReadonlySet<string>;
  readonly regionsShown: boolean;
  readonly selectedRegionId: string | null;
  readonly onSelectRegion: (id: string | null) => void;
  readonly measurements: readonly OverlayMeasurement[];
  /** Инструменты обмера; `null` - обмер не идёт, щелчки относятся к чертежу. */
  readonly tools: ToolController | null;
  readonly calibration: SheetCalibration;
  readonly canCalibrate: boolean;
  /** Лист обрабатывается: над чертежом идёт луч. */
  readonly scanning: boolean;
  /** Идёт отметка участка: на узком экране подсказка и отмена стоят на плане. */
  readonly marking: boolean;
  readonly onZoomChange: (percent: number) => void;
  readonly onError: (code: string) => void;
  readonly look: IDrawingLook;
  readonly onMasksChange: (shown: boolean) => void;
  /** Полоса и карточка поверх чертежа. */
  readonly overlay: ReactNode;
  readonly sceneTools: ReactNode;
  /** Карточка под 3D в «Рядом». */
  readonly sceneFooter: ReactNode;
}

/** Холст листа: чертёж, слои поверх него, рисование и 3D. */
export const SheetCanvas: FC<ISheetCanvasProps> = ({
  projectId,
  guided,
  guideTools,
  guideView,
  revisionId,
  backend,
  page,
  camera,
  mode,
  compact,
  tool,
  cad,
  sourcePainter,
  sourcePicker,
  control,
  regions,
  hiddenTypes,
  regionsShown,
  selectedRegionId,
  onSelectRegion,
  measurements,
  tools,
  calibration,
  canCalibrate,
  scanning,
  marking,
  onZoomChange,
  onError,
  look,
  onMasksChange,
  overlay,
  sceneTools,
  sceneFooter,
}) => {
  const mask = cad.side.monolith;
  const { points } = calibration;
  return (
    <CanvasPanes
      guided={guided}
      guideView={guideView}
      beside={cad.beside}
      overlay={overlay}
      sceneTools={sceneTools}
      sceneFooter={sceneFooter}
      scene={
        control || mode !== 'cad' ? null : cad.mask3d ? (
          <MaskSheet3dLazy
            backend={revisionId === cad.mask3d.sheet.revision_id ? backend : null}
            key={`${cad.mask3d.latestJob?.job_id}:${cad.mask3d.sheet.id}`}
            projectId={projectId}
            state={
              guided
                ? { ...cad.mask3d, guideTools, layers: DEFAULT_MONOLITH_VISIBLE_LAYERS }
                : cad.mask3d
            }
          />
        ) : cad.floor3d || cad.floor3dPending ? (
          <CadFloor3dOverlay
            projectId={projectId}
            params={cad.floor3d?.params ?? null}
            link={cad.floor3d?.link ?? null}
            onExit={() => cad.floor3dPending?.onExit()}
          />
        ) : null
      }
    >
      <DrawingViewport
        backend={backend}
        documentKey={revisionId}
        sheet={page}
        regions={regions}
        hiddenTypes={hiddenTypes}
        overlayVisible={!control && regionsShown}
        selectedId={selectedRegionId}
        onSelect={onSelectRegion}
        camera={camera}
        tool={control && tool === 'scale' ? 'pointer' : tool}
        scaleDraft={control ? null : calibration.draft}
        measurements={control ? [] : measurements}
        tools={tools}
        extraPainter={control ? control.painter : (cad.painter ?? sourcePainter)}
        pageOpacity={control || guided ? 1 : cad.pageOpacity}
        shared={!control && mode === 'cad' && cad.beside}
        compact={compact}
        onViewChange={(state) => onZoomChange(Math.round(state.scale * 100))}
        onError={onError}
        look={look}
        onMasksChange={onMasksChange}
      />
      {page && !control && scanning && <ScanBeam />}
      {!control && mode === 'cad' && cad.bar?.loading && (
        <p
          role="status"
          className="pointer-events-none absolute top-[var(--s-4)] left-1/2 z-10 m-0 -translate-x-1/2 rounded-[var(--radius-sm)] bg-surface-raised px-[var(--s-4)] py-[var(--s-2)] text-xs whitespace-nowrap text-muted shadow-[var(--shadow-1)]"
        >
          Загрузка контуров…
        </p>
      )}
      {!control && cad.capture && <CadRemarkCapture {...cad.capture} />}
      {compact && marking && (
        <CaptureHint
          onCancel={() => {
            cad.side.view?.remarks?.onMarkingChange(false);
            if (mask?.review?.drawing) mask.review.cancelFrame();
          }}
        />
      )}
      {page && mask?.review?.draft && (
        <MaskFramePopover
          key={`${projectId}:${revisionId}:${page.pageIndex}`}
          camera={camera}
          page={page}
          rect={mask.review.draft}
          number={(mask.sheet.review_frames?.length ?? 0) + 1}
          busy={mask.updating}
          error={mask.updateError}
          issue={mask.review.frameIssue}
          rechecking={mask.review.rechecking}
          hidden={
            mode !== 'cad' ||
            !!control ||
            (!cad.beside && (!!cad.mask3d || !!cad.floor3d || !!cad.floor3dPending))
          }
          initialText={guided ? mask.review.recovered?.text : undefined}
          onText={guided ? mask.review.rememberText : undefined}
          onSave={mask.review.saveFrame}
          onCancel={mask.review.cancelFrame}
        />
      )}
      {!control && cad.zoneCapture && <CadZoneCapture {...cad.zoneCapture} />}
      {!control && cad.styleCapture && <CadStyleCapture {...cad.styleCapture} />}
      {!control && cad.zoneEdit && <CadZoneEdit key={cad.zoneEdit.zoneId} {...cad.zoneEdit} />}
      {!control && cad.zoneSplit && <CadZoneSplit key={cad.zoneSplit.zoneId} {...cad.zoneSplit} />}
      {!control && cad.constructionPicker && (
        <CadConstructionPicker
          {...cad.constructionPicker}
          disabled={tool === 'scale'}
          // Панорама точек не ставит: щелчок с ней выбирает, как и без обмера.
          tools={tool === 'pointer' ? tools : null}
        />
      )}
      {!control && cad.tenderPicker && (
        <CadTenderPicker {...cad.tenderPicker} disabled={tool === 'scale'} />
      )}
      {!control &&
        !cad.tenderPicker &&
        cad.painter === null &&
        tool !== 'scale' &&
        sourcePicker && <CadTenderPicker {...sourcePicker} />}
      {canCalibrate && points && (
        <div className="absolute top-[var(--s-4)] left-[var(--s-4)] z-10">
          <ScaleDialog
            pointA={points.a}
            pointB={points.b}
            geometry={calibration.page}
            pending={calibration.pending}
            error={calibration.error}
            onCancel={calibration.cancel}
            onConfirm={calibration.save}
          />
        </div>
      )}
    </CanvasPanes>
  );
};

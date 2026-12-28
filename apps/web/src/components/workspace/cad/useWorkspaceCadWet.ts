'use client';

import { useMemo, useState } from 'react';

import type { CadPreviewRead, CadWetSheetRead } from '@quantor/api-client';

import type {
  IWetContour,
  IWetManual,
  IWetSeed,
  IWorkspaceCadWet,
} from '@/components/cad/wet/types';
import {
  buildWetShapes,
  contourPickIndex,
  createWetPainter,
  readWetColors,
  wetPickIndex,
} from '@/components/cad/wet/wet-painter';
import { anchorOf, relinkSeed, type IWetAnchor } from '@/components/cad/wet/wet-relink';
import type { SideKind } from '@/components/cad/wet/wet-texts';
import { wetErrorText } from '@/lib/cad/errors';
import type { ICadFrame, IPageSize } from '@/lib/cad/frame';
import type { ICadViewParams } from '@/lib/cad/view-queries';
import { useCadWetSheet } from '@/lib/cad/wet-queries';
import { buildSnapIndex } from '@/lib/cad/zone-snap';
import { extractCode } from '@/lib/errors';
import { useTheme } from '@/lib/theme';
import { useCompact } from '@/lib/use-compact';
import type { Camera, Viewport } from '@/lib/viewer/camera';
import { revealBox } from '@/lib/viewer/reframe';
import type { NormalizedBounds } from '@/lib/viewer/spatial-index';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';
import { useWorkspaceStore } from '@/store/workspace';

import { useRevealBesidePane } from '../useRevealBesidePane';

import type { IWorkspaceCadConstructionPicker } from './types';
import { useWallSnapIndex } from './useWallSnapIndex';
import type { IWorkspaceCadZonesState } from './useWorkspaceCadZones';

interface IInput {
  /** Родитель вида; `null` - вида нет, запросов нет. */
  readonly params: ICadViewParams | null;
  readonly preview: CadPreviewRead | null;
  readonly frame: ICadFrame | null;
  readonly pageSize: IPageSize | null;
  readonly camera: Camera;
  readonly viewportSize: () => Viewport;
  /** Флаг `cad.export` включён и вкладка CAD открывалась хотя бы раз. */
  readonly load: boolean;
  /** Открыт раздел «Мокрые помещения»: только на нём они рисуются и выбираются на чертеже. */
  readonly open: boolean;
  /** На плане уже рисуют или правят другое: обводка и выбор щелчком ждут. */
  readonly blocked: boolean;
  /** 3D закрывает план: показать план, чтобы выбранное и обводка были видны. */
  readonly onShowPlan: () => void;
}

export interface IWorkspaceCadWetState {
  /** Раздел; `null` - мокрых помещений на листе быть не может, раздела нет. */
  readonly side: IWorkspaceCadWet | null;
  /** Слой наложения; `null` - рисовать нечего. `clear` - других рисовальщиков под ним нет. */
  readonly painter: (clear: boolean) => LayerPainter | null;
  /** Выбор щелчком по плану; `null` - раздел закрыт. */
  readonly picker: IWorkspaceCadConstructionPicker | null;
  /** Слой рисования контура; `null` - не рисуют. */
  readonly capture: IWorkspaceCadZonesState['capture'];
}

const NO_ZONES: NonNullable<IWorkspaceCadZonesState['capture']>['zones'] = [];
const NEXT_SIDE: Readonly<Record<SideKind, SideKind>> = {
  wall: 'door',
  door: 'open',
  open: 'wall',
};

/** Показывать ли раздел: лист, который не план этажа, - только если на нём что-то уже решали. */
const hasSection = (data: CadWetSheetRead): boolean =>
  data.status !== 'not_floor' || data.rooms.length > 0 || data.warnings.length > 0;

interface IDraft {
  readonly scope: string | null;
  readonly seed: IWetSeed;
  /** Расчёт, из которого взяты id в `seed`, и их места на листе. */
  readonly anchor: IWetAnchor;
  readonly contour: IWetContour | null;
}

export const useWorkspaceCadWet = ({
  params,
  preview,
  frame,
  pageSize,
  camera,
  viewportSize,
  load,
  open,
  blocked,
  onShowPlan,
}: IInput): IWorkspaceCadWetState => {
  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readWetColors();
  }, [theme]);
  const compact = useCompact();

  const enabled = load && params !== null;
  const query = useCadWetSheet(params, enabled);
  const data = query.data ?? null;
  // Конструкции ещё не считались (404) - раздела нет, как и самих конструкций.
  const failed = data === null && query.isError && extractCode(query.error) !== 'NOT_FOUND';
  const loadError =
    failed && extractCode(query.error) !== 'CAD_WALLS_NOT_READY' ? wetErrorText(query.error) : null;

  const scope = params
    ? `${params.revisionId}:${params.jobId}:${params.pageIndex}:${params.view}`
    : null;

  // Номера помещений живут внутри одного расчёта: после пересчёта тот же id - другое помещение.
  const pickScope = data === null ? null : `${scope}:${data.walls_sha256}`;
  const [picked, setPicked] = useState<{ scope: string | null; id: string | null }>({
    scope: null,
    id: null,
  });
  const activeId = picked.scope === pickScope ? picked.id : null;
  const select = (id: string | null) => setPicked({ scope: pickScope, id });

  const [draftState, setDraft] = useState<IDraft | null>(null);
  const draft = draftState?.scope === scope ? draftState : null;
  // Контур хранится в долях листа и пересчёт переживает, другой лист и уход из раздела - нет.
  if (draftState !== null && (draft === null || (!open && draft.contour === null))) setDraft(null);

  const page = useMemo(
    () => (frame && pageSize ? { frame, size: pageSize } : null),
    [frame, pageSize],
  );
  // Стены пересчитали - id марки и прежнего контура берутся из свежей ведомости.
  const linked = useMemo(
    () => (draft === null ? null : relinkSeed(draft.seed, draft.anchor, data, page)),
    [draft, data, page],
  );

  const shown = open && enabled && data !== null && hasSection(data);
  const { shapes, marks } = useMemo(
    () =>
      data && frame && pageSize ? buildWetShapes(data, frame, pageSize) : { shapes: [], marks: [] },
    [data, frame, pageSize],
  );
  const contour = draft?.contour ?? null;
  const painter = useMemo(
    () => (clear: boolean) =>
      shown && (shapes.length > 0 || marks.length > 0 || contour !== null)
        ? createWetPainter({ shapes, marks, contour, colors, activeId }, { clear })
        : null,
    [shown, shapes, marks, contour, colors, activeId],
  );

  const boundsOf = (id: string): NormalizedBounds | null => {
    const mark = marks.find((item) => item.id === id)?.at;
    if (mark) return { minX: mark.x, minY: mark.y, maxX: mark.x, maxY: mark.y };
    return shapes.find((shape) => shape.id === id)?.bounds ?? null;
  };
  const reveal = (id: string) => {
    onShowPlan();
    const bounds = boundsOf(id);
    if (bounds && pageSize) revealBox(camera, bounds, pageSize, viewportSize());
  };
  useRevealBesidePane({
    id: shown ? activeId : null,
    boundsOf,
    camera,
    page: pageSize,
    viewportSize,
  });

  const disabledReason = compact
    ? 'Обвести помещение можно на компьютере или на широком экране.'
    : frame === null
      ? 'Масштаб листа не подтверждён: обвести помещение нельзя.'
      : pageSize === null
        ? 'Обводка станет доступна, когда загрузится лист.'
        : blocked
          ? 'Сначала закончите начатое на чертеже.'
          : null;
  const drawing = shown && draft !== null && contour === null && disabledReason === null;

  const wallIndex = useWallSnapIndex(preview, frame, pageSize, drawing);
  const walls = useMemo(() => {
    if (!drawing || !pageSize || !frame) return null;
    const mm = { x: pageSize.width * frame.mmPerPt, y: pageSize.height * frame.mmPerPt };
    return { ...(wallIndex ?? buildSnapIndex([])), mm };
  }, [drawing, pageSize, frame, wallIndex]);

  const setSide = (index: number, next: (kind: SideKind) => SideKind) =>
    setDraft((current) =>
      current?.contour
        ? {
            ...current,
            contour: {
              ...current.contour,
              sides: current.contour.sides.map((kind, at) => (at === index ? next(kind) : kind)),
            },
          }
        : current,
    );

  const manual: IWetManual = {
    disabledReason,
    seed: linked?.seed ?? null,
    lost: linked?.lost ?? null,
    contour,
    onStart: (seed) => {
      if (data === null) return;
      onShowPlan();
      setDraft({ scope, seed, anchor: anchorOf(seed, data, page), contour: null });
    },
    onSideChange: (index, kind) => setSide(index, () => kind),
    onRedraw: () => setDraft((current) => (current ? { ...current, contour: null } : null)),
    onCancel: () => setDraft(null),
  };

  const index = useMemo(
    () => (contour ? contourPickIndex(contour) : wetPickIndex(shapes, marks)),
    [contour, shapes, marks],
  );
  const picker: IWorkspaceCadConstructionPicker | null =
    shown && !blocked && !drawing && pageSize !== null
      ? {
          camera,
          page: pageSize,
          index,
          onPick: (id) => {
            if (contour) {
              if (id !== null) setSide(Number(id), (kind) => NEXT_SIDE[kind]);
              return;
            }
            select(id);
            // На узком экране раздел закрыт: выбор на плане его открывает.
            if (id !== null) useWorkspaceStore.getState().openRight();
          },
        }
      : null;

  const side: IWorkspaceCadWet | null =
    enabled && params !== null && (data === null ? loadError !== null : hasSection(data))
      ? {
          data,
          loadError,
          onReload: () => void query.refetch(),
          params,
          activeId,
          onSelect: (id) => {
            select(id);
            if (id !== null) reveal(id);
          },
          manual,
        }
      : null;

  return {
    side,
    painter,
    picker,
    capture:
      drawing && pageSize !== null
        ? {
            camera,
            page: pageSize,
            // Вид зоны задаёт только цвет и то, что контур замыкается.
            kind: 'room_apartment',
            zones: NO_ZONES,
            walls,
            onComplete: (points) =>
              setDraft((current) =>
                current
                  ? { ...current, contour: { points, sides: points.map(() => 'wall' as const) } }
                  : null,
              ),
            onExit: () => setDraft(null),
          }
        : null,
  };
};

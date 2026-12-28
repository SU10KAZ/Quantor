'use client';

import type { TenderSourceSheetDetailRead, TenderSourceViewRead } from '@quantor/api-client';
import { useCallback, useMemo, useRef, useState } from 'react';

import type { ICadTenderPicker } from '@/components/cad/tender/CadTenderPicker';
import type { ICadFrame } from '@/lib/cad/frame';
import { composePainters } from '@/lib/cad/remarks-painter';
import { readTenderColors } from '@/lib/tender/colors';
import { buildTenderPaintData } from '@/lib/tender/geometry';
import { tenderInfo, type ITenderRef } from '@/lib/tender/info';
import { clipToAreas, insideAreas, planAreas } from '@/lib/tender/source-clip';
import { createTenderPainter, hitTender } from '@/lib/tender/painter';
import {
  createSourceMarksPainter,
  groupSourceMarks,
  hitMark,
  sourceMarkId,
  type ISourceMarkData,
} from '@/lib/tender/source-marks';
import {
  sourceBadge,
  sourceCaption,
  useTenderSourceSheet,
  useTenderSourceSheets,
  type ISourceBadge,
} from '@/lib/tender/sources';
import { useTheme } from '@/lib/theme';
import type { Camera, Viewport } from '@/lib/viewer/camera';
import type { LayerPainter } from '@/lib/viewer/viewport-layer';

/** Крупнее этого переход к отметке не приближает: мелкая подпись не растягивается на весь экран. */
const FOCUS_MAX_SCALE = 3;
/** Одинаковую подпись прибора ближе этого не повторяем, px. */
const LABEL_REPEAT_GAP_PX = 40;

export interface ISourceSheetEntry {
  /** Подпись листа в списке и на вкладке. */
  readonly label: string;
  readonly title: string;
  readonly badges: readonly ISourceBadge[];
  /** Виды базы с планов листа: по ним открывается этаж в 3D. */
  readonly views: readonly TenderSourceViewRead[];
  readonly calcs: number;
}

/** Данные и действия правой панели «Данные с листа». */
export interface ISourcePanel {
  readonly detail: TenderSourceSheetDetailRead | null;
  readonly isPending: boolean;
  readonly isError: boolean;
  readonly error: unknown;
  readonly onRetry: () => void;
  /** Общий переключатель «Отметки листа». */
  readonly overlayOn: boolean;
  readonly onOverlayChange: (on: boolean) => void;
  readonly hiddenCalcs: ReadonlySet<string>;
  readonly onCalcVisible: (calcId: string, visible: boolean) => void;
  readonly selectedMarkId: string | null;
  /** Выделить отметку и перевести камеру на неё. */
  readonly onSelectMark: (markId: string) => void;
}

export interface IWorkspaceSources {
  readonly pages: ReadonlyMap<number, ISourceSheetEntry>;
  /** Есть ли данные на открытом листе. */
  readonly active: boolean;
  /** Открытый лист в списке источников; `null` - не источник. */
  readonly sheet: ISourceSheetEntry | null;
  readonly painter: LayerPainter | null;
  readonly picker: ICadTenderPicker | null;
  readonly panel: ISourcePanel;
}

export interface IUseWorkspaceSourcesInput {
  readonly projectId: string;
  readonly revisionId: string | null;
  readonly pageIndex: number | null;
  /** Размер открытого листа у отрисовщика; `null` - ещё не известен. */
  readonly page: {
    readonly pageIndex: number;
    readonly width: number;
    readonly height: number;
  } | null;
  readonly camera: Camera;
  readonly viewportSize: () => Viewport;
}

interface IPicked {
  readonly ref: ITenderRef | null;
  readonly markId: string | null;
  readonly anchor: { x: number; y: number } | null;
}

export const useWorkspaceSources = ({
  projectId,
  revisionId,
  pageIndex,
  page,
  camera,
  viewportSize,
}: IUseWorkspaceSourcesInput): IWorkspaceSources => {
  const theme = useTheme();
  const colors = useMemo(() => {
    void theme;
    return readTenderColors();
  }, [theme]);

  const list = useTenderSourceSheets(revisionId === null ? null : projectId, revisionId);
  const pages = useMemo(
    () =>
      new Map<number, ISourceSheetEntry>(
        (list.data?.sheets ?? [])
          .filter((row) => row.revision_id === revisionId)
          .map((row) => [
            row.page_index,
            {
              label: sourceCaption(row),
              title: row.title,
              badges: row.disciplines.map((discipline) => sourceBadge(discipline, row.kind)),
              views: row.views,
              calcs: row.calcs,
            },
          ]),
      ),
    [list.data, revisionId],
  );
  const sheet = pageIndex === null ? null : (pages.get(pageIndex) ?? null);

  // Подробности запрашиваются только для листа из списка: остальные листы не источники.
  const query = useTenderSourceSheet(
    revisionId !== null && pageIndex !== null && sheet !== null
      ? { projectId, revisionId, pageIndex }
      : null,
  );
  const detail = sheet !== null ? (query.data ?? null) : null;

  const [overlayOn, setOverlayOn] = useState(true);
  const [hiddenCalcs, setHiddenCalcs] = useState<ReadonlySet<string>>(() => new Set<string>());

  const sheetKey = `${revisionId}:${pageIndex}`;
  const [picked, setPicked] = useState<IPicked | null>(null);
  const [pickedSheet, setPickedSheet] = useState(sheetKey);
  if (pickedSheet !== sheetKey) {
    setPickedSheet(sheetKey);
    setPicked(null);
  }

  const size = useMemo(
    () =>
      page !== null && page.pageIndex === pageIndex
        ? { width: page.width, height: page.height }
        : null,
    [page, pageIndex],
  );
  const visibleCalcs = useMemo(
    () =>
      overlayOn && detail !== null
        ? detail.calcs.filter((calc) => !hiddenCalcs.has(calc.calc_id))
        : [],
    [overlayOn, detail, hiddenCalcs],
  );

  // Сети заданы в мм кадра листа: начало - левый верхний угол страницы.
  const networks = useMemo(() => {
    if (detail === null || size === null || visibleCalcs.length === 0) return null;
    const frame: ICadFrame = { originX: 0, originY: 0, mmPerPt: detail.mm_per_pt };
    return buildTenderPaintData({
      layers: visibleCalcs,
      frame,
      page: size,
      colorOf: colors.colorOf,
      accent: colors.accent,
      halo: colors.halo,
      selected: picked?.ref ?? null,
    });
  }, [detail, size, visibleCalcs, colors, picked?.ref]);

  const marks = useMemo<ISourceMarkData | null>(() => {
    if (size === null) return null;
    const items = groupSourceMarks(
      visibleCalcs.flatMap((calc) =>
        calc.marks.map((mark, index) => {
          const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = mark.area_pt;
          return {
            id: sourceMarkId(calc.version_id, index),
            areaPt: [x0, y0, x1, y1] as const,
            color: colors.colorOf(calc.system),
          };
        }),
      ),
      size,
    );
    return items.length === 0
      ? null
      : {
          marks: items,
          aspect: size.height / size.width,
          accent: colors.accent,
          selectedId: picked?.markId ?? null,
        };
  }, [size, visibleCalcs, colors, picked?.markId]);

  // Сети движка выходят за планы на поле листа: рисуем и выбираем только внутри планов.
  const areas = useMemo(
    () => (size === null ? [] : planAreas(visibleCalcs, size)),
    [visibleCalcs, size],
  );

  const painter = useMemo(
    () =>
      composePainters(
        networks
          ? clipToAreas(
              createTenderPainter(networks, { clear: false, repeatGapPx: LABEL_REPEAT_GAP_PX }),
              areas,
            )
          : null,
        marks ? createSourceMarksPainter(marks, { clear: networks === null }) : null,
      ),
    [networks, areas, marks],
  );

  // Плашка просмотрщика отдаёт в `onPick` только объект расчёта: точку щелчка для отметки помним здесь.
  const lastHit = useRef<{ point: { x: number; y: number }; tolerance: number } | null>(null);
  const picker = useMemo<ICadTenderPicker | null>(
    () =>
      size !== null && (networks !== null || marks !== null)
        ? {
            camera,
            page: size,
            hit: (point, tolerance) => {
              lastHit.current = { point, tolerance };
              return networks && insideAreas(areas, point)
                ? hitTender(networks, point, tolerance)
                : null;
            },
            onPick: (ref, anchor) => {
              if (ref !== null) {
                setPicked({ ref, markId: null, anchor });
                return;
              }
              const last = lastHit.current;
              const markId = marks && last ? hitMark(marks, last.point, last.tolerance) : null;
              setPicked(markId === null ? null : { ref: null, markId, anchor: null });
            },
            onDismiss: () =>
              setPicked((current) =>
                current === null || current.anchor === null
                  ? current
                  : { ...current, anchor: null },
              ),
            popover:
              picked?.ref != null && picked.anchor !== null
                ? { info: tenderInfo(picked.ref), anchor: picked.anchor }
                : null,
          }
        : null,
    [size, networks, areas, marks, camera, picked],
  );

  const onCalcVisible = useCallback((calcId: string, visible: boolean) => {
    setHiddenCalcs((current) => {
      const next = new Set(current);
      if (visible) next.delete(calcId);
      else next.add(calcId);
      return next;
    });
  }, []);

  const onSelectMark = (markId: string): void => {
    for (const calc of detail?.calcs ?? []) {
      const found = calc.marks.find((_, index) => sourceMarkId(calc.version_id, index) === markId);
      if (!found) continue;
      // Скрытую отметку включаем: переход к пустому месту ничего не объясняет.
      setOverlayOn(true);
      onCalcVisible(calc.calc_id, true);
      setPicked({ ref: null, markId, anchor: null });
      const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = found.area_pt;
      if (size !== null) {
        camera.fitRect(
          { x: x0, y: y0, width: x1 - x0, height: y1 - y0 },
          viewportSize(),
          FOCUS_MAX_SCALE,
        );
      }
      return;
    }
  };

  return {
    pages,
    // Ответ 404 - данных нет.
    active: sheet !== null && query.data !== null,
    sheet,
    painter,
    picker,
    panel: {
      detail,
      isPending: sheet !== null && query.isPending,
      isError: query.isError,
      error: query.error,
      onRetry: () => void query.refetch(),
      overlayOn,
      onOverlayChange: setOverlayOn,
      hiddenCalcs,
      onCalcVisible,
      selectedMarkId: picked?.markId ?? null,
      onSelectMark,
    },
  };
};

'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { MaskPlan } from '@/components/projects/building3d/SlabPreview';
import { Button, cx } from '@/components/ui';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { schematicPlan, sheetViews } from '@/lib/cad/mask-sheet-plan';
import { classifyMonolithLayer } from '@/lib/cad/monolith-painter';
import { slabPlan } from '@/lib/cad/slab-preview';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { prefersReducedMotion } from '@/lib/motion';
import { useTheme } from '@/lib/theme';
import { useCompact } from '@/lib/use-compact';

import type { IWorkspaceCadMask3d } from '../types';
import { SCENE_3D_ROOT, Scene3dControls } from './Scene3dControls';

const SELECT = 'rounded border border-border bg-surface p-2 text-text max-lg:min-h-[44px]';

export function MaskSheet3d({
  projectId,
  state,
}: {
  projectId: string;
  state: IWorkspaceCadMask3d;
}) {
  const { masks, layers, sheet, focusId } = state;
  const building = useBuildingMasks(projectId, true);
  const preview = building.data?.preview;
  const matching =
    preview?.revision_id === sheet.revision_id &&
    building.data?.sources.some(
      (s) => s.revision_id === sheet.revision_id && s.job_id === state.latestJob?.job_id,
    );
  const views = useMemo(() => (masks ? sheetViews(masks) : []), [masks]);
  const focusView = useMemo(() => {
    if (!focusId) return undefined;
    const target = masks?.elements.find((el) => el.id === focusId)?.details?.view;
    return typeof target === 'string' && views.includes(target) ? target : undefined;
  }, [focusId, masks, views]);
  const [chosen, setChosen] = useState(focusView ?? '');
  const [level, setLevel] = useState('');
  const view = views.includes(chosen) ? chosen : views[0];
  // Маски могут прийти позже выбора. После перехода вид можно менять вручную.
  const [seen, setSeen] = useState({ focusId, focusView });
  if (seen.focusId !== focusId || seen.focusView !== focusView) {
    setSeen({ focusId, focusView });
    if (focusView && focusView !== view) {
      setChosen(focusView);
      setLevel('');
    }
  }
  const floors = useMemo(
    () => (matching ? preview?.floors.filter((f) => f.view === view) : undefined),
    [matching, preview, view],
  );
  const row = useMemo(
    () => floors?.find((f) => String(f.floor) === level) ?? floors?.[0],
    [floors, level],
  );
  const plan = useMemo(() => {
    if (!masks || !view) return null;
    if (!row || !preview) return schematicPlan(masks, view, layers);
    const elements =
      preview.verticals_m[view]?.filter((el) => layers[classifyMonolithLayer(el.kind)]) ?? [];
    if (!layers.slab && !elements.length) return null;
    const assembled = slabPlan(
      { ...preview, verticals_m: { [view]: elements } },
      [row],
      layers.slab ? 'both' : 'verticals',
      true,
    );
    // У разных видов на листе может совпадать номер этажа.
    return { ...assembled, cameraKey: `${view}:${row.floor}` };
  }, [masks, view, row, preview, layers]);
  const viewer = useRef<IBuildingViewer | null>(null);
  const [failed, setFailed] = useState(false);
  const narrow = useCompact();
  const [controlsOpen, setControlsOpen] = useState(false);
  const theme = useTheme();
  // Сцена живёт дольше рендера: выбор отдаётся в свежее состояние.
  const pick = useRef(state.onPickElement);
  useEffect(() => {
    pick.current = state.onPickElement;
  });
  const host = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    try {
      const scene = createBuildingViewer(element, {
        reducedMotion: prefersReducedMotion(),
        onSelect: () => {},
        onHover: () => {},
        onOpenDetail: () => {},
        onSelectElement: (id) => pick.current(id),
      });
      viewer.current = scene;
      return () => {
        scene.dispose();
        viewer.current = null;
      };
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  const floor = plan?.floors[0];
  // В сборке плита может быть общей, без id отдельных масок.
  const selectedId =
    focusId &&
    !failed &&
    (floor?.maskVerticals?.some((part) => part.id === focusId) ||
      (!floor?.hideSlab && floor?.levels.some((part) => part.id === focusId)))
      ? focusId
      : null;
  useEffect(() => {
    viewer.current?.setElement(selectedId);
  }, [selectedId, plan]);
  const noTop = !!row && row.vertical_top_mm === null;
  const note = (
    <p className={narrow ? undefined : 'border-t border-border bg-surface p-3 text-xs'}>
      {failed && 'WebGL недоступен. Показан план. '}
      {!row
        ? 'Схема одного вида · высота и толщина условные, без расчёта объёмов.'
        : noTop
          ? 'Нет соседней плиты в сборке. Стены и колонны показаны контурами.'
          : 'Стены и колонны показаны до низа следующей плиты. Высота условная.'}
    </p>
  );
  return (
    <section
      aria-label="3D листа по контурам КР"
      className={cx('absolute inset-0 z-20 flex min-h-0 flex-col bg-bg', narrow && SCENE_3D_ROOT)}
    >
      <Scene3dControls
        compact={narrow}
        open={controlsOpen}
        onOpenChange={setControlsOpen}
        attention={[failed, noTop].filter(Boolean).length}
        wideClassName="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-2 text-xs"
        lead={
          <strong className={narrow ? 'min-w-0 truncate text-xs' : undefined}>
            Лист {sheet.page_index} · Контуры КР
          </strong>
        }
      >
        <div className={narrow ? 'flex flex-none flex-wrap items-center gap-2' : 'contents'}>
          {views.length > 1 && (
            <select
              aria-label="Вид плана"
              className={SELECT}
              value={view}
              onChange={(e) => {
                setChosen(e.target.value);
                setLevel('');
              }}
            >
              {views.map((v) => (
                <option key={v} value={v}>
                  Вид {v}
                </option>
              ))}
            </select>
          )}
          {row && (
            <select
              aria-label="Этаж на листе"
              className={SELECT}
              value={row.floor}
              onChange={(e) => setLevel(e.target.value)}
            >
              {floors?.map((f) => (
                <option key={f.floor} value={f.floor}>
                  Этаж {f.floor}
                </option>
              ))}
            </select>
          )}
          {floor && <span>Стены и колонны: {floor.maskVerticals?.length ?? 0}</span>}
          {!failed && plan && (
            <Button
              compact
              onClick={() => {
                viewer.current?.fit();
                setControlsOpen(false);
              }}
            >
              Вписать
            </Button>
          )}
        </div>
        {narrow && note}
      </Scene3dControls>
      {focusId && !selectedId && !state.masksLoading && !state.masksError && (
        <p role="status" className="bg-surface px-3 py-2 text-xs [overflow-wrap:anywhere]">
          Контур {focusId}
          {focusView && focusView !== view
            ? ` относится к виду ${focusView}`
            : ' выделен только на плане'}
        </p>
      )}
      <div className="relative min-h-0 flex-1">
        {!plan ? (
          <p role="status" className="p-4 text-sm">
            {state.masksError ??
              (state.masksLoading
                ? 'Загрузка контуров…'
                : 'Нет видимых конструкций. Включите слои контуров КР.')}
          </p>
        ) : failed ? (
          <MaskPlan plan={plan} />
        ) : (
          <div
            ref={host}
            role="img"
            aria-label="Модель листа"
            className="absolute inset-0 cursor-grab active:cursor-grabbing"
          />
        )}
      </div>
      {!narrow && note}
    </section>
  );
}

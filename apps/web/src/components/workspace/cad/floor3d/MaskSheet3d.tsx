'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { MaskPlan } from '@/components/projects/building3d/SlabPreview';
import { Button } from '@/components/ui';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { schematicPlan, sheetViews } from '@/lib/cad/mask-sheet-plan';
import { classifyMonolithLayer } from '@/lib/cad/monolith-painter';
import { slabPlan } from '@/lib/cad/slab-preview';
import { useBuildingMasks } from '@/lib/cad/useBuildingMasks';
import { useTheme } from '@/lib/theme';

import type { IWorkspaceCadMask3d } from '../types';

export function MaskSheet3d({
  projectId,
  state,
}: {
  projectId: string;
  state: IWorkspaceCadMask3d;
}) {
  const { masks, layers, sheet } = state;
  const building = useBuildingMasks(projectId, true);
  const preview = building.data?.preview;
  const matching =
    preview?.revision_id === sheet.revision_id &&
    building.data?.sources.some(
      (s) => s.revision_id === sheet.revision_id && s.job_id === state.latestJob?.job_id,
    );
  const views = useMemo(() => (masks ? sheetViews(masks) : []), [masks]);
  const [chosen, setChosen] = useState('');
  const [level, setLevel] = useState('');
  const view = views.includes(chosen) ? chosen : views[0];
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
    return slabPlan(
      { ...preview, verticals_m: { [view]: elements } },
      [row],
      layers.slab ? 'both' : 'verticals',
      true,
    );
  }, [masks, view, row, preview, layers]);
  const viewer = useRef<IBuildingViewer | null>(null);
  const [failed, setFailed] = useState(false);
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
        reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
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
  // Смена выбора модель не пересобирает; после смены плана подсветку ставит сама сцена.
  useEffect(() => {
    viewer.current?.setElement(state.focusId || null);
  }, [state.focusId, plan]);
  const floor = plan?.floors[0];
  return (
    <section
      aria-label="3D листа по маскам КР"
      className="absolute inset-0 z-20 flex min-h-0 flex-col bg-bg"
    >
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-2 text-xs">
        <strong>Лист {sheet.page_index} · Маски КР</strong>
        {views.length > 1 && (
          <select
            aria-label="Вид плана"
            className="rounded border border-border bg-surface p-2 text-text"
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
            className="rounded border border-border bg-surface p-2 text-text"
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
        {floor && <span>Вертикали: {floor.maskVerticals?.length ?? 0}</span>}
        {!failed && plan && (
          <Button compact onClick={() => viewer.current?.fit()}>
            Вписать
          </Button>
        )}
      </div>
      <div className="relative min-h-0 flex-1">
        {!plan ? (
          <p role="status" className="p-4 text-sm">
            {state.masksError ??
              (state.masksLoading
                ? 'Загрузка масок…'
                : 'Нет видимых конструкций. Включите слои маски КР.')}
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
      <p className="border-t border-border bg-surface p-3 text-xs">
        {failed && 'WebGL недоступен. Показан план. '}
        {!row
          ? 'Схема одного вида · высота и толщина условные, без расчёта объёмов.'
          : row.vertical_top_mm === null
            ? 'Нет соседней плиты в сборке. Вертикали показаны контурами.'
            : 'Вертикали показаны до низа следующей плиты. Высота условная.'}
      </p>
    </section>
  );
}

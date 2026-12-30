'use client';

import type { CadSlabFloorRead, CadSlabPreviewRead } from '@quantor/api-client';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/ui';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { elevationText } from '@/lib/cad/floor-names';
import { ifcExportHref } from '@/lib/project-sections';
import { useModelIfcEnabled } from '@/lib/cad/model-ifc-queries';
import { sheetName } from '@/lib/cad/sheet-building-text';
import { floorState, sheetRefOfPage } from '@/lib/cad/sheet-places';
import { slabCsv, slabPlan, type MaskLayer } from '@/lib/cad/slab-preview';
import { prefersReducedMotion } from '@/lib/motion';
import { useTheme } from '@/lib/theme';

import { MaskPlan } from './MaskPlan';
import { planTones } from './ModelColors';
import { modelSelect } from './model-select';
import { useBuildingChrome } from './shell/building-chrome';
import { BuildingShell } from './shell/BuildingShell';
import { FloorRail } from './shell/FloorRail';
import { Disclosure } from './shell/Disclosure';
import { SlabFloorCard } from './SlabFloorCard';
import { SlabLayers, type SlabMode } from './SlabLayers';
import { SlabWholeCard } from './SlabWholeCard';
import { useSnapshotUpload } from './useSnapshotUpload';

const download = (data: CadSlabPreviewRead) => {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([slabCsv(data)], { type: 'text/csv;charset=utf-8' }));
  link.download = `slabs-preview-${data.inputs_sha256.slice(0, 12)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

interface ISlabPreviewProps {
  projectId?: string;
  data: CadSlabPreviewRead;
  grid: string | null;
  floor: string | null;
  startWithStairs?: boolean;
  onChange: (grid: string, floor: string | null) => void;
  onOpen: (page: number) => void;
  onCheck: (row: CadSlabFloorRead) => void;
}

/** Экран листа КР берёт план отсюда. */
export { MaskPlan } from './MaskPlan';

const pageOf = (view: string): number => Number(view.split('.')[0]);
const nameOf = (floor: number): string => `${floor < 0 ? `−${-floor}` : floor} этаж`;

/** Модель по одному тому КР: плиты со стенами и колоннами, корпус целиком, один этаж или план. */
export const SlabPreview = ({
  projectId,
  data,
  grid,
  floor,
  startWithStairs = false,
  onChange,
  onOpen,
  onCheck,
}: ISlabPreviewProps) => {
  const { places, masksUnverified } = useBuildingChrome();
  const ifcEnabled = useModelIfcEnabled();
  const [measuring, setMeasuring] = useState(false);
  const groups = Object.keys(data.by_grid_m3);
  const current = grid && groups.includes(grid) ? grid : (groups[0] ?? '');
  const rows = useMemo(() => data.floors.filter((row) => row.grid === current), [data, current]);
  const selected = rows.find((row) => String(row.floor) === floor);
  const [mode, setMode] = useState<SlabMode>(startWithStairs ? 'solo' : 'all');
  const [failed, setFailed] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [layer, setLayer] = useState<MaskLayer>('both');
  const [isolateStairs, setIsolateStairs] = useState(startWithStairs);
  const viewer = useRef<IBuildingViewer | null>(null);
  const selectedKey = useRef<string | null>(null);
  const theme = useTheme();
  const focus = selected ?? rows.at(-1);
  const single = mode !== 'all' || failed;
  const flat = mode === 'plan' || failed;
  const isolated = single ? focus : undefined;
  const stairs = (data.stairs ?? []).filter((s) => s.grid === current);
  const flights = stairs.filter((s) => s.floor === focus?.floor);
  const target = flights[0] ?? stairs[0];
  const stairMode = isolateStairs && single && flights.length > 0;
  const plan = useMemo(
    () => slabPlan(data, isolated ? [isolated] : rows, stairMode ? 'stairs' : layer),
    [data, rows, isolated, layer, stairMode],
  );
  const change = useRef(onChange);
  useEffect(() => {
    change.current = onChange;
  }, [onChange]);
  const host = useCallback(
    (element: HTMLDivElement | null) => {
      if (!element) return;
      try {
        viewer.current = createBuildingViewer(element, {
          reducedMotion: prefersReducedMotion(),
          onHover: (key) => viewer.current?.setStyle(selectedKey.current, key),
          onSelect: (key) => {
            if (key === null) setMode('all');
            change.current(current, key);
          },
          onOpenDetail: (key) => {
            change.current(current, key);
            setMode('solo');
          },
        });
      } catch {
        setFailed(true);
      }
      return () => {
        viewer.current?.dispose();
        viewer.current = null;
      };
    },
    [current],
  );
  useEffect(() => {
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan, flat, current]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  useEffect(() => {
    selectedKey.current = selected && !single ? String(selected.floor) : null;
    viewer.current?.setStyle(selectedKey.current, null);
    viewer.current?.setExploded(exploded && !single);
  }, [selected, exploded, single, plan, flat]);
  useEffect(() => {
    viewer.current?.setMeasuring(measuring);
  }, [measuring, flat, current]);
  // Снимок для главной - только с исходного вида: корпус целиком, ничего не выбрано и не скрыто.
  const untouched = !single && selected === undefined && !exploded && layer === 'both';
  useSnapshotUpload(
    viewer,
    untouched ? { version: `slab:${data.inputs_sha256}:${current}` } : null,
  );

  const chooseMode = (next: SlabMode) => {
    if (next === 'all') setIsolateStairs(false);
    if (next !== 'all' && focus) onChange(current, String(focus.floor));
    setMode(next);
  };
  const active = single ? focus : selected;
  const excluded = Object.entries(data.excluded);
  const showWhole = () => {
    setIsolateStairs(false);
    setMode('all');
    viewer.current?.fit();
    onChange(current, null);
  };
  const toggleStairs = () => {
    if (stairMode) {
      setIsolateStairs(false);
      setLayer('both');
      return;
    }
    if (!target) return;
    onChange(current, String(target.floor));
    setMode(failed ? 'plan' : 'solo');
    setIsolateStairs(true);
  };
  return (
    <BuildingShell
      label="Модель по листам КР"
      current={active ? nameOf(active.floor) : 'Всё здание'}
      unverified={masksUnverified}
      whole={active === undefined}
      onWhole={showWhole}
      measuring={measuring && !flat}
      onMeasure={
        flat
          ? undefined
          : () => {
              setExploded(false);
              setMeasuring(!measuring);
            }
      }
      rail={
        <FloorRail
          picker={
            groups.length > 1 && (
              <select
                aria-label="Корпус"
                className={`${modelSelect} w-full`}
                value={current}
                onChange={(e) => {
                  setMode('all');
                  onChange(e.target.value, null);
                }}
              >
                {groups.map((g) => (
                  <option key={g} value={g}>
                    Корпус {g}
                  </option>
                ))}
              </select>
            )
          }
          groups={[
            {
              key: current,
              label: null,
              floors: [...rows].reverse().map((row) => ({
                key: String(row.floor),
                name: nameOf(row.floor),
                note: elevationText(row.top_mm),
                state: floorState(places, [sheetRefOfPage(data.revision_id, pageOf(row.view))]),
              })),
            },
          ]}
          selectedKey={active ? String(active.floor) : null}
          onWhole={showWhole}
          onSelect={(key) => onChange(current, key)}
          onHover={(key) => viewer.current?.setStyle(selectedKey.current, key)}
        />
      }
      stage={
        flat ? (
          <div className="absolute inset-0 flex flex-col pt-[60px]">
            {failed && (
              <p className="px-[var(--s-4)] text-center text-xs text-muted">
                WebGL недоступен, показан план
              </p>
            )}
            <div className="min-h-0 flex-1">
              <MaskPlan plan={plan} />
            </div>
          </div>
        ) : (
          <div
            ref={host}
            role="img"
            aria-label="Конструкции корпуса в 3D"
            className="absolute inset-0 cursor-grab overflow-hidden active:cursor-grabbing"
          />
        )
      }
      layers={
        <SlabLayers
          mode={mode}
          flatOnly={failed}
          onMode={chooseMode}
          layer={layer}
          onLayer={setLayer}
          exploded={exploded && !single}
          explodeDisabled={single || measuring}
          onExploded={setExploded}
          stairs={
            target
              ? {
                  count: stairs.length,
                  floor: target.floor,
                  inferred: stairMode
                    ? flights.reduce((n, flight) => n + flight.inferred.length, 0)
                    : null,
                }
              : null
          }
          onStairs={toggleStairs}
          tones={planTones(plan)}
        />
      }
      download={
        <div className="divide-y divide-border">
          {projectId !== undefined && ifcEnabled && (
            <Link className="block p-5 text-accent" href={ifcExportHref(projectId)}>
              Выгрузка IFC по томам КР →
            </Link>
          )}
          <section className="flex flex-col items-start gap-[var(--s-2)] p-[var(--s-5)] text-xs text-muted">
            <h3 className="text-sm font-medium text-text">Плиты в таблице</h3>
            <p>CSV по всем корпусам и этажам</p>
            <Button onClick={() => download(data)}>Скачать CSV</Button>
          </section>
        </div>
      }
      card={
        <>
          {active ? (
            <SlabFloorCard
              row={active}
              name={nameOf(active.floor)}
              state={floorState(places, [sheetRefOfPage(data.revision_id, pageOf(active.view))])}
              verticals={data.verticals_m[active.view]?.length ?? 0}
              onOpen={onOpen}
              onCheck={() => onCheck(active)}
            />
          ) : (
            <SlabWholeCard
              data={data}
              grid={current}
              rows={rows}
              onSelect={(next) => onChange(current, String(next))}
              onCheck={onCheck}
            />
          )}
          {excluded.length > 0 && (
            <div className="px-[var(--s-5)] py-[var(--s-2)]">
              <Disclosure title={`Не построено, ${excluded.length}`}>
                <ul aria-label="Не построено" className="flex flex-col gap-[var(--s-3)] text-xs">
                  {excluded.map(([key, reasons]) => (
                    <li key={key} className="[overflow-wrap:anywhere]">
                      <Button onClick={() => onOpen(pageOf(key))}>{sheetName(key)}</Button>
                      <p className="mt-[var(--s-1)] text-muted">{reasons.join(', ')}</p>
                    </li>
                  ))}
                </ul>
              </Disclosure>
            </div>
          )}
        </>
      }
    />
  );
};

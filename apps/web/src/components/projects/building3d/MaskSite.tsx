'use client';

import type { CadMaskSiteRead } from '@quantor/api-client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { Button, StatusBadge } from '@/components/ui';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { inZone, siteKey, sitePlan, siteZones, type SiteZone } from '@/lib/cad/mask-site';
import type { MaskLayer } from '@/lib/cad/slab-preview';
import { useTheme } from '@/lib/theme';

import { MaskLayerSelect, MaskPlan } from './SlabPreview';

interface IMaskSiteProps {
  site: CadMaskSiteRead;
  zone: SiteZone;
  onZone: (zone: SiteZone) => void;
  onOpen: (page: number) => void;
}

export const MaskSite = ({ site, zone, onZone, onOpen }: IMaskSiteProps) => {
  const [layer, setLayer] = useState<MaskLayer>('both');
  const [key, setKey] = useState<string | null>(null);
  const [solo, setSolo] = useState(false);
  const [trial, setTrial] = useState(!!site.trial);
  const [unresolved, setUnresolved] = useState(false);
  const [top, setTop] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const [exploded, setExploded] = useState(zone === 'underground');
  const theme = useTheme();
  const viewer = useRef<IBuildingViewer | null>(null);
  const selected = useRef<string | null>(null);
  const rows = site.levels.filter((r) => inZone(r, zone));
  const active = rows.find((r) => siteKey(r) === key) ?? (failed ? rows[0] : undefined);
  const isolated =
    active && (solo || failed || active.separate) ? `${active.slab_view}:${active.top_mm}` : null;
  const plan = useMemo(
    () => sitePlan(site, zone, layer, isolated, trial, unresolved, top),
    [site, zone, layer, isolated, trial, unresolved, top],
  );
  const probes = trial ? site.trial?.views : undefined;
  const slab =
    active && (zone === 'all' || zone === active.zone) ? probes?.[active.slab_view] : undefined;
  const vertical =
    active?.vertical_view && (zone === 'all' || zone === (active.vertical_zone ?? active.zone))
      ? probes?.[active.vertical_view]
      : undefined;
  const elevations = [
    ...new Set(slab?.patches?.filter((p) => p.thickness_mm !== null).map((p) => p.top_mm)),
  ].sort((a, b) => a - b);
  const checks = [...new Set([slab, vertical])];
  const candidates = vertical?.supports ?? [];
  const host = useCallback((el: HTMLDivElement | null) => {
    if (!el) return;
    try {
      viewer.current = createBuildingViewer(el, {
        reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
        onHover: (k) => viewer.current?.setStyle(selected.current, k),
        onSelect: (k) => {
          setKey(k);
          if (!k) {
            setSolo(false);
            setTop(null);
          }
        },
        onOpenDetail: (k) => {
          setKey(k);
          setSolo(true);
        },
      });
    } catch {
      setFailed(true);
    }
    return () => {
      viewer.current?.dispose();
      viewer.current = null;
    };
  }, []);
  useEffect(() => {
    viewer.current?.setPlan(plan, readBuildingViewerColors());
  }, [plan]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  useEffect(() => {
    selected.current = isolated ? null : key;
    viewer.current?.setStyle(selected.current, null);
    viewer.current?.setExploded(exploded && !isolated);
  }, [key, exploded, isolated, plan]);
  const clear = () => {
    setSolo(false);
    setTop(null);
    setKey(null);
  };
  return (
    <section
      aria-label="Общая модель по маскам КР"
      className="flex min-h-0 flex-1 flex-col overflow-y-auto lg:flex-row lg:overflow-hidden"
    >
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex flex-wrap items-center gap-2 p-3">
          {(Object.keys(siteZones) as SiteZone[]).map((value) => (
            <Button
              compact
              key={value}
              variant={zone === value ? 'primary' : 'default'}
              aria-pressed={zone === value}
              onClick={() => {
                clear();
                setLayer('both');
                onZone(value);
              }}
            >
              {siteZones[value]}
            </Button>
          ))}
          <MaskLayerSelect
            layer={layer}
            onChange={(value) => {
              setLayer(value);
              setTop(null);
            }}
          />
          {site.trial && (
            <>
              <Button
                compact
                aria-pressed={trial}
                onClick={() => {
                  setTrial(!trial);
                  setUnresolved(false);
                  setTop(null);
                }}
              >
                {trial ? 'Показать исходную' : 'Показать пробную'}
              </Button>
              {trial && (
                <label className="flex items-center gap-1 text-xs">
                  <input
                    type="checkbox"
                    checked={unresolved}
                    onChange={(e) => setUnresolved(e.target.checked)}
                  />
                  Спорные вертикали
                </label>
              )}
            </>
          )}
          {!failed && (
            <>
              <Button
                compact
                aria-pressed={exploded}
                disabled={!!isolated}
                onClick={() => setExploded(!exploded)}
              >
                {exploded && !isolated ? 'Собрать этажи' : 'Разнести этажи'}
              </Button>
              <Button compact onClick={() => viewer.current?.fit()}>
                Вписать
              </Button>
            </>
          )}
        </div>
        <div className="relative h-[52dvh] min-h-64 lg:h-auto lg:min-h-0 lg:flex-1">
          {!plan ? (
            <p className="p-5 text-muted">В выбранном слое нет контуров. Выберите другой слой.</p>
          ) : failed ? (
            <MaskPlan plan={plan} />
          ) : (
            <div
              ref={host}
              role="img"
              aria-label="Объект в 3D"
              className="absolute inset-0 cursor-grab active:cursor-grabbing"
            />
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t border-border bg-surface px-4 py-3 text-xs">
          {failed && <span>WebGL недоступен. Выберите план в списке.</span>}
          {active ? (
            <>
              <strong>
                {active.label} · {formatElevation(top ?? active.top_mm)} м
              </strong>
              <Button compact onClick={() => onOpen(Number(active.slab_view.split('.')[0]))}>
                Плита · {active.slab_view}
              </Button>
              {active.vertical_view && active.vertical_view !== active.slab_view && (
                <Button compact onClick={() => onOpen(Number(active.vertical_view?.split('.')[0]))}>
                  Вертикали · {active.vertical_view}
                </Button>
              )}
              {!failed && !isolated && (
                <Button compact onClick={() => setSolo(true)}>
                  Только этот уровень
                </Button>
              )}
              {!failed && (
                <Button compact onClick={clear}>
                  {isolated ? 'Назад к сборке' : 'Снять выбор'}
                </Button>
              )}
              {active.note && !slab?.patches?.length && (
                <span className="w-full">{active.note}</span>
              )}
            </>
          ) : (
            <span>
              Выберите уровень в списке или на модели. Двойной щелчок — показать его отдельно.
            </span>
          )}
        </div>
      </div>
      <aside className="shrink-0 border-l border-border bg-surface p-4 text-sm lg:w-[360px] lg:overflow-y-auto">
        <StatusBadge tone="warning">{probes ? 'Проба' : 'Обзор'} · вне подсчёта</StatusBadge>
        <p className="my-3 text-xs text-muted">
          Общие оси по виду {site.reference}. Высоты условные по планам и разрезам.{' '}
          {probes
            ? `Неразобранные зоны показаны поверхностью. Проба ${site.trial?.sha256.slice(0, 10)}.`
            : 'Плиты с перепадами показаны поверхностью на одной отметке.'}
        </p>
        {probes && (
          <p className="mb-3 flex flex-wrap gap-2 text-xs">
            <span className="text-success">● Добавленные опоры</span>
            <span className="text-warning">● Утолщения</span>
            {unresolved && <span className="text-danger">● Спорные</span>}
          </p>
        )}
        {probes && active && (
          <div className="my-3 space-y-2 text-xs">
            {!!candidates.length && (
              <p>
                Колонны: {candidates.filter((c) => c.kind === 'column').length}. Другие опоры:{' '}
                {candidates.filter((c) => c.kind === 'vertical').length}. Спорные:{' '}
                {candidates.filter((c) => c.kind === 'unresolved').length}.
              </p>
            )}
            {!!slab?.patches?.length && (
              <p>
                Зоны (верх / толщина):{' '}
                {[
                  ...new Set(
                    slab.patches
                      .filter((p) => p.thickness_mm)
                      .map((p) => `${formatElevation(p.top_mm)} м / ${p.thickness_mm} мм`),
                  ),
                ].join('; ')}
              </p>
            )}
            {elevations.length > 1 && (
              <div className="flex flex-wrap gap-1">
                <span className="w-full">Показать плиту по отметке верха:</span>
                {elevations.map((value) => (
                  <Button
                    compact
                    key={value}
                    aria-pressed={top === value}
                    variant={top === value ? 'primary' : 'default'}
                    onClick={() => {
                      setTop(value);
                      setLayer('slabs');
                      setSolo(true);
                    }}
                  >
                    {formatElevation(value)} м
                  </Button>
                ))}
                {top !== null && (
                  <Button
                    compact
                    onClick={() => {
                      setTop(null);
                      setLayer('both');
                    }}
                  >
                    Весь уровень
                  </Button>
                )}
              </div>
            )}
            {checks
              .flatMap((c) => c?.notes ?? [])
              .map((text, i) => (
                <p key={i}>{text}</p>
              ))}
            <div className="flex flex-wrap gap-1">
              {[...new Set(checks.flatMap((c) => c?.pages ?? []))].map((page) => (
                <Button compact key={page} onClick={() => onOpen(page)}>
                  PDF {page}
                </Button>
              ))}
            </div>
          </div>
        )}
        {zone !== 'tower' && zone !== 'podium' && (
          <p className="my-2 flex items-center gap-2 text-xs">
            <span className="h-3 w-3 rounded-sm bg-[var(--cad-construction-masonry)]" />
            Плиты подземной части
          </p>
        )}
        {(['underground', 'podium', 'tower'] as const).map((group) => {
          const list = rows.filter((r) => (zone === 'all' ? r.zone : zone) === group);
          if (!list.length) return null;
          return (
            <div key={group}>
              <h3 className="mt-4 mb-1 font-semibold">{siteZones[group]}</h3>
              {list.map((r) => (
                <button
                  type="button"
                  key={siteKey(r)}
                  aria-pressed={active === r}
                  className="flex w-full cursor-pointer justify-between gap-2 border-t border-border px-1 py-2 text-left text-xs hover:bg-accent-soft aria-pressed:bg-accent-soft aria-pressed:text-accent"
                  onClick={() => {
                    setKey(siteKey(r));
                    setTop(null);
                    setLayer('both');
                    setSolo(!!r.separate);
                  }}
                >
                  <span>
                    {r.separate && probes?.[r.slab_view]?.patches?.length
                      ? 'Техподполье · зоны'
                      : r.label}
                  </span>
                  <span className="shrink-0 tabular-nums">{formatElevation(r.top_mm)} м</span>
                </button>
              ))}
            </div>
          );
        })}
      </aside>
    </section>
  );
};

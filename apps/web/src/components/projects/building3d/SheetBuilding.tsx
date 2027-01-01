'use client';

import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FC,
  type ReactNode,
} from 'react';

import { Button, cx, StatusBadge } from '@/components/ui';
import { readBuildingViewerColors } from '@/lib/cad/building-viewer-colors';
import { createBuildingViewer, type IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { elevationText } from '@/lib/cad/floor-names';
import Link from 'next/link';
import { useModelIfcEnabled } from '@/lib/cad/model-ifc-queries';
import { sharedRelease, type ISheetSource, type ISheetStorey } from '@/lib/cad/sheet-building';
import { layoutSheetBuilding } from '@/lib/cad/sheet-building-layout';
import { createSheetPlanner, storeyRange, type SheetKind } from '@/lib/cad/sheet-building-plan';
import { useSheetBuilding } from '@/lib/cad/sheet-building-queries';
import { floorState, sheetRefOfPage } from '@/lib/cad/sheet-places';
import { countOf } from '@/lib/format';
import { useTheme } from '@/lib/theme';

import { useBuildingChrome } from './shell/building-chrome';
import { BuildingShell } from './shell/BuildingShell';
import { Check } from './shell/Check';
import { FloorRail } from './shell/FloorRail';
import { Disclosure } from './shell/Disclosure';
import { PanelGroup } from './shell/PanelGroup';
import { SheetBuildingQuantities } from './SheetBuildingQuantities';
import { WholeCard } from './shell/WholeCard';
import { SheetBuildingFilters, type FloorChoice } from './SheetBuildingFilters';
import { SheetPlanPreviews } from './SheetPlanPreviews';
import { SheetBuildingGaps } from './SheetBuildingGaps';
import { useBuildingFrame } from './useBuildingFrame';
import { NO_IFC_CHOICE, SheetBuildingIfc } from './SheetBuildingIfc';
import { ReviewMark, SheetBuildingStorey, storeyName, storeyState } from './SheetBuildingStorey';
import { SheetBuildingVolumes } from './SheetBuildingVolumes';
import { useSnapshotUpload } from './useSnapshotUpload';

export interface ISheetBuildingProps {
  readonly projectId: string;
  readonly sources: readonly ISheetSource[];
  /** Том, открытый отдельно (живёт в адресе страницы); `null` - общая сцена. */
  readonly solo: string | null;
  readonly soloFrame?: 'building' | 'volume';
  readonly onSolo: (revisionId: string | null, frame?: 'building' | 'volume') => void;
  /** Открыть лист тома: номер страницы PDF с 1. */
  readonly onOpen: (page: number, revisionId: string) => void;
}

const ALL_KINDS: ReadonlySet<SheetKind> = new Set(['slab', 'foundation', 'vertical', 'beam']);

/**
 * Черновик здания по контурам КР: все тома в одной сцене. Локальные оси и другие сетки
 * разнесены только для просмотра. Одобрения здесь нет: листы принимают на их странице.
 */
export const SheetBuilding: FC<ISheetBuildingProps> = ({
  projectId,
  sources,
  solo: requested,
  soloFrame = 'volume',
  onSolo,
  onOpen,
}) => {
  const volumes = useSheetBuilding(projectId, sources);
  // Единственный том в своих осях можно открыть сразу. Разные системы не совмещаем.
  const only = volumes.length === 1 ? volumes[0]?.volume : null;
  const local =
    only?.storeys.length &&
    !only.previews?.length &&
    only.storeys.every((storey) => storey.frame === 'volume')
      ? only.revisionId
      : null;
  const solo = sources.some((item) => item.revisionId === requested) ? requested : local;
  const selectedVolume = volumes.find((v) => v.source.revisionId === solo)?.volume;
  const frame = useBuildingFrame(
    requested ? selectedVolume : null,
    solo === null ? 'building' : soloFrame,
  );
  const { places, masksUnverified } = useBuildingChrome();
  const ifcEnabled = useModelIfcEnabled();
  // Живёт здесь: закрытие панели размонтирует выгрузку, а выбор должен дождаться возвращения.
  const [ifcChoice, setIfcChoice] = useState(NO_IFC_CHOICE);
  const [measureOn, setMeasuring] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [off, setOff] = useState<ReadonlySet<string>>(new Set());
  const [kinds, setKinds] = useState(ALL_KINDS);
  const [floor, setFloor] = useState<FloorChoice>(undefined);
  const [cutMm, setCutMm] = useState<number | null>(null);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [labels, setLabels] = useState(true);
  const [failed, setFailed] = useState(false);
  const theme = useTheme();
  const [planner] = useState(createSheetPlanner);
  const deferredCut = useDeferredValue(cutMm);

  const ready = useMemo(() => volumes.flatMap(({ volume }) => volume ?? []), [volumes]);
  const release = sharedRelease(ready);
  const { storeys, detached } = useMemo(() => {
    if (solo !== null)
      return {
        storeys: selectedVolume?.storeys.filter((item) => item.frame === frame) ?? [],
        detached: new Map<string, string>(),
      };
    return layoutSheetBuilding(ready, release);
  }, [ready, selectedVolume, solo, release, frame]);
  const measuring = measureOn && !detached.size;
  const names = useMemo(
    () => new Map(sources.map((source) => [source.revisionId, source.name])),
    [sources],
  );
  const plan = useMemo(
    () =>
      planner(
        storeys,
        {
          detached,
          volumes: new Set([...names.keys()].filter((id) => solo !== null || !off.has(id))),
          kinds,
          floor,
          cutMm: deferredCut,
        },
        (revisionId) => names.get(revisionId) ?? '',
      ),
    [planner, storeys, detached, names, solo, off, kinds, floor, deferredCut],
  );
  const review = useMemo(() => storeys.filter((item) => item.sheetAccepted !== true), [storeys]);
  const reviewKeys = useMemo(() => new Set(review.map((item) => item.key)), [review]);
  // На листе бывает несколько видов: считаем листы, а не этажи.
  const reviewSheets = new Set(review.map((item) => `${item.revisionId}:${item.page}`)).size;
  // Цвета материалов в легенде слоёв - только у принятых: остальные тела янтарные.
  const acceptedPlan = useMemo(
    () => plan && { ...plan, floors: plan.floors.filter((item) => !reviewKeys.has(item.key)) },
    [plan, reviewKeys],
  );
  const stateOf = (storey: ISheetStorey) =>
    storeyState(storey, floorState(places, [sheetRefOfPage(storey.revisionId, storey.page)]));
  const floors = useMemo(
    () =>
      [...new Set(storeys.map((storey) => storey.floor))].sort(
        (a, b) => (a ?? Infinity) - (b ?? Infinity),
      ),
    [storeys],
  );
  const range = useMemo(
    () =>
      storeys.reduce<[number, number] | null>((all, storey) => {
        const [low, high] = storeyRange(storey);
        return all ? [Math.min(all[0], low), Math.max(all[1], high)] : [low, high];
      }, null),
    [storeys],
  );

  const loaded = volumes.filter(({ volume }) => volume !== null).length;
  const loading = volumes.some((item) => item.loading);
  const visible = plan !== null && plan.labels.length > 0;
  const canExplode =
    !measuring &&
    floor === undefined &&
    new Set(
      plan?.floors
        .filter((item) => plan.hidden?.get(item.key) !== 'all')
        .map((item) => item.floor.base_z_mm),
    ).size > 1;
  const spread = exploded && canExplode;
  const selected =
    !plan || plan.hidden?.get(selectedKey ?? '') === 'all'
      ? undefined
      : storeys.find((storey) => storey.key === selectedKey);

  const viewer = useRef<IBuildingViewer | null>(null);
  const picked = useRef<string | null>(null);
  // При смене условной раскладки вписываем сцену заново, иначе прежний том может уйти из кадра.
  const camera = useRef({ scope: '', touched: false, key: '' });
  const host = useCallback((element: HTMLDivElement | null) => {
    if (!element) return undefined;
    const touch = () => {
      camera.current.touched = true;
    };
    element.addEventListener('pointerdown', touch);
    element.addEventListener('wheel', touch, { passive: true });
    try {
      viewer.current = createBuildingViewer(element, {
        reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
        onHover: (key) => viewer.current?.setStyle(picked.current, key),
        onSelect: setSelectedKey,
        onOpenDetail: setSelectedKey,
      });
    } catch {
      setFailed(true);
    }
    return () => {
      element.removeEventListener('pointerdown', touch);
      element.removeEventListener('wheel', touch);
      viewer.current?.dispose();
      viewer.current = null;
    };
  }, []);
  useEffect(() => {
    const scope = solo ?? (detached.size ? `layout:${release}:${loaded}` : 'building');
    if (camera.current.scope !== scope) camera.current = { scope, touched: false, key: '' };
    if (!camera.current.touched) camera.current.key = `${scope}:${loaded}`;
    viewer.current?.setPlan(
      plan && { ...plan, reviewKeys, cameraKey: camera.current.key },
      readBuildingViewerColors(),
    );
  }, [plan, reviewKeys, solo, loaded, detached.size, release]);
  useEffect(() => {
    viewer.current?.setColors(readBuildingViewerColors());
  }, [theme]);
  useEffect(() => {
    viewer.current?.setExploded(spread);
  }, [spread]);
  useEffect(() => {
    viewer.current?.setMeasuring(measuring);
  }, [measuring]);
  const activeKey = selected?.key ?? null;
  useEffect(() => {
    picked.current = activeKey;
    viewer.current?.setStyle(activeKey, null);
  }, [activeKey]);

  // Снимок для главной - когда загрузка закончена и ничего не скрыто. Том с ошибкой его не держит,
  // но готовый снимок такая модель не заменяет.
  const whole =
    visible &&
    !detached.size &&
    !spread &&
    (solo === null || (local !== null && requested === null)) &&
    off.size === 0 &&
    kinds.size === ALL_KINDS.size &&
    floor === undefined &&
    cutMm === null &&
    deferredCut === null &&
    !loading;
  // Ключ строкой: свод томов пересчитывается чаще, чем меняется модель.
  const tomes = volumes
    .map(({ source, volume }) => `${source.jobId}${volume === null ? '-' : '+'}`)
    .join();
  useSnapshotUpload(
    viewer,
    whole ? { version: `kr:${release}:${tomes}`, partial: loaded < volumes.length } : null,
  );

  const chooseSolo = (revisionId: string | null, preferred?: 'building' | 'volume') => {
    setSelectedKey(null);
    setFloor(undefined);
    setCutMm(null);
    setIfcChoice(NO_IFC_CHOICE);
    if (preferred) onSolo(revisionId, preferred);
    else onSolo(revisionId);
  };

  const showAll = () => {
    setOff(new Set());
    setKinds(ALL_KINDS);
    setFloor(undefined);
    setCutMm(null);
  };
  const selectFloor = (key: string) => {
    // Этаж скрыт срезом или слоем: выбор из списка возвращает его на модель.
    if (!plan || plan.hidden?.get(key) === 'all') showAll();
    setSelectedKey(key);
  };
  const showWhole = () => {
    setSelectedKey(null);
    if (solo === null) viewer.current?.fit();
    else chooseSolo(null);
  };

  let message: ReactNode = null;
  if (failed) message = 'Не удалось запустить 3D: в браузере недоступен WebGL.';
  else if (visible) message = null;
  else if (storeys.length > 0)
    message = (
      <>
        По этим условиям показывать нечего.
        <Button onClick={showAll}>Показать всё</Button>
      </>
    );
  else if (loading) message = 'Собираем модель по листам…';
  else if (loaded === 0) message = 'Модель не построена. Причины — в панели «Конструкции».';
  else if (solo !== null) message = 'В выбранной системе координат нет построенных видов.';
  else message = 'Нет пригодных для 3D контуров. Причины указаны в разделе «Не построено видов».';

  const shownVolumes =
    solo === null ? volumes : volumes.filter(({ source }) => source.revisionId === solo);
  // Вид, который стоит в модели не целиком, в число непостроенных не входит.
  const gaps = shownVolumes
    .flatMap(({ volume }) => volume?.notBuilt ?? [])
    .filter((item) => !item.partial).length;
  const omittedBeams = shownVolumes
    .flatMap(({ volume }) => volume?.omitted ?? [])
    .reduce((sum, item) => sum + (item.kind === 'beams' ? item.count : 0), 0);
  const hasPreview = storeys.some((item) => item.previewOf);
  const groups = [...names].flatMap(([id, name]) => {
    const own = storeys
      .filter((storey) => storey.revisionId === id)
      .sort((a, b) => b.topMm - a.topMm);
    return own.length === 0
      ? []
      : [
          {
            key: id,
            label: names.size > 1 ? name : null,
            floors: own.map((storey) => ({
              key: storey.key,
              name: storeyName(storey),
              note: detached.get(storey.key) ?? elevationText(storey.topMm),
              state: stateOf(storey),
              title: storey.title ?? undefined,
            })),
          },
        ];
  });
  return (
    <BuildingShell
      label="Черновая модель по листам КР"
      current={selected ? storeyName(selected) : 'Всё здание'}
      unverified={masksUnverified && (!visible || !reviewSheets || failed)}
      whole={selected === undefined}
      onWhole={showWhole}
      measuring={measuring}
      onMeasure={
        failed || detached.size > 0
          ? undefined
          : () => {
              setExploded(false);
              setMeasuring(!measuring);
            }
      }
      notes={() => (
        <>
          {visible && !failed && reviewSheets > 0 && (
            <span className="inline-flex rounded-full border border-border bg-surface px-[var(--s-3)]">
              <ReviewMark>
                На проверке: {countOf(reviewSheets, ['лист', 'листа', 'листов'])}
              </ReviewMark>
            </span>
          )}
          {detached.size > 0 && (
            <StatusBadge tone="warning" dot={false} wrap>
              Разные сетки · положение условное
              {hasPreview && ' · отдельные виды вне объёмов и IFC'}
            </StatusBadge>
          )}
          {solo !== null && (
            <StatusBadge dot={false} wrap>
              Только {names.get(solo)}, {frame === 'building' ? 'на сетке здания' : 'в своих осях'}
            </StatusBadge>
          )}
          {loading && (
            <span
              role="status"
              className="rounded-full border border-border bg-surface px-[var(--s-3)] text-xs text-muted"
            >
              Загружено томов: {loaded} из {volumes.length}
            </span>
          )}
        </>
      )}
      rail={
        <FloorRail
          groups={groups}
          selectedKey={activeKey}
          onWhole={showWhole}
          onSelect={selectFloor}
          onHover={(key) => viewer.current?.setStyle(picked.current, key)}
        />
      }
      stage={
        <>
          <div
            ref={host}
            role="img"
            aria-label="Черновая модель здания в 3D. Вращение - перетаскиванием, в том числе вид снизу; масштаб - колесом или щипком. Щелчок выбирает этаж"
            className={cx(
              'absolute inset-0 cursor-grab overflow-hidden active:cursor-grabbing',
              !labels && '[&>[data-level-label]]:hidden',
            )}
          />
          {message && (
            <div className="absolute inset-0 z-10 grid place-content-center justify-items-center gap-3 p-6 text-center text-sm text-muted">
              {message}
            </div>
          )}
        </>
      }
      layers={
        <div className="divide-y divide-border">
          <SheetBuildingFilters
            plan={acceptedPlan}
            reviewSheets={reviewSheets}
            hasBeams={storeys.some((storey) => storey.beams.length > 0)}
            kinds={kinds}
            onKinds={setKinds}
            floors={floors}
            floor={floor}
            onFloor={setFloor}
            range={range}
            cutMm={cutMm}
            onCut={setCutMm}
          />
          <PanelGroup title="Вид">
            <Check checked={spread} disabled={!canExplode} onChange={setExploded}>
              Разнести этажи
            </Check>
            <Check checked={labels} onChange={setLabels}>
              Подписи этажей на модели
            </Check>
          </PanelGroup>
          <section aria-label="Тома">
            <h3 className="px-[var(--s-5)] pt-[var(--s-4)] text-xs font-medium text-muted">
              Тома, {sources.length}
            </h3>
            <SheetBuildingVolumes
              volumes={volumes}
              off={off}
              solo={solo}
              release={release}
              frame={frame}
              onOff={setOff}
              onSolo={chooseSolo}
            />
          </section>
        </div>
      }
      download={
        ifcEnabled && (
          <div className="divide-y divide-border">
            <SheetBuildingIfc
              projectId={projectId}
              volumes={volumes}
              solo={solo}
              choice={ifcChoice.volume === null && solo ? { volume: solo, frame } : ifcChoice}
              onChoice={setIfcChoice}
            />
          </div>
        )
      }
      card={
        <>
          {selected ? (
            <SheetBuildingStorey
              storey={selected}
              volumeName={[names.get(selected.revisionId), detached.get(selected.key)]
                .filter(Boolean)
                .join(' · ')}
              state={stateOf(selected)}
              onOpen={() => onOpen(selected.page, selected.revisionId)}
            />
          ) : (
            <WholeCard>
              {reviewSheets > 0 && (
                <Link
                  className="inline-flex min-h-11 items-center text-sm text-accent hover:underline"
                  prefetch={false}
                  href={
                    '/projects/' +
                    projectId +
                    '/building3d?source=masks&list=1&filter=focus' +
                    (solo ? '&revision=' + encodeURIComponent(solo) : '')
                  }
                >
                  Что проверить в первую очередь →
                </Link>
              )}
              <SheetBuildingQuantities volumes={shownVolumes} multiple={names.size > 1} />
            </WholeCard>
          )}
          {loaded > 0 && (
            <div className="px-[var(--s-5)] py-[var(--s-2)]">
              <SheetPlanPreviews volumes={shownVolumes} onOpen={onOpen} />
              <Disclosure title={`Не построено видов, ${gaps}`}>
                <SheetBuildingGaps projectId={projectId} volumes={shownVolumes} onOpen={onOpen} />
              </Disclosure>
              {omittedBeams > 0 && (
                <p className="text-xs text-muted">Пропущено балок в томах КР · {omittedBeams}</p>
              )}
            </div>
          )}
        </>
      }
    />
  );
};

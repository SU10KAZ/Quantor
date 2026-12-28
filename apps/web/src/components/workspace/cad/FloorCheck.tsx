'use client';

import {
  readCadFloorCheck,
  type CadFloorCheckLayer,
  type CadFloorCheckRead,
  type CadSectionCheckRead,
  type SheetRead,
} from '@quantor/api-client';
import { useQuery } from '@tanstack/react-query';
import Link from 'next/link';
import { useMemo, useState } from 'react';

import { Button, StatusBadge } from '@/components/ui';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { createPlanPainter, type INormalizedPolygon } from '@/lib/cad/monolith-painter';
import { parseFloorCheck, sheetPosition } from '@/lib/cad/workspace-url';
import { unwrap } from '@/lib/queries';
import type { Camera, ContentSize, Viewport } from '@/lib/viewer/camera';
import { FloorTrial } from './FloorTrial';

type Kind = CadFloorCheckLayer['kind'];
const styles: Record<Kind, { label: string; stroke: string; fill: string }> = {
  slab: { label: 'Плита с вырезами', stroke: '#047857', fill: '#10b98126' },
  vertical: { label: 'Стены и колонны', stroke: '#0369a1', fill: '#0ea5e975' },
  slab_delta: { label: 'Различия плит', stroke: '#b45309', fill: '#f59e0b80' },
  only_here: { label: 'Стены и колонны только здесь', stroke: '#4338ca', fill: '#6366f1a0' },
  only_there: { label: 'Стены и колонны только у соседа', stroke: '#a21caf', fill: '#d946efa0' },
  outside: { label: 'За плитой и в вырезах', stroke: '#b91c1c', fill: '#ef4444bb' },
  duplicate: { label: 'Повтор контура стены или колонны', stroke: '#831843', fill: '#f43f5e75' },
};

const polygon = (part: CadFloorCheckLayer['polygons_norm'][number]): INormalizedPolygon => {
  let x0 = Infinity,
    y0 = Infinity,
    x1 = -Infinity,
    y1 = -Infinity;
  for (const ring of part) {
    for (const [x, y] of ring) {
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      y0 = Math.min(y0, y);
      y1 = Math.max(y1, y);
    }
  }
  return { bounds: [x0, y0, x1, y1], rings: part.map((ring) => ring.flat()) };
};

const prepare = (input: CadFloorCheckLayer[] | undefined) =>
  Object.entries(styles).flatMap(([kind, style]) => {
    const layer = input?.find((l) => l.kind === kind);
    return layer ? [{ ...layer, style, polygons: layer.polygons_norm.map(polygon) }] : [];
  });

const labelParts = (boxes: CadSectionCheckRead['labels_norm']) =>
  boxes.map(([x, y, u, v]) =>
    polygon([
      [
        [x, y],
        [u, y],
        [u, v],
        [x, v],
        [x, y],
      ],
    ]),
  );

const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3 });
const percent = (n: number | null) =>
  n === null ? 'нет сравнения' : n < 1 && n >= 0.99995 ? '< 100 %' : `${number.format(n * 100)} %`;

function FloorMetrics({ data }: { data: CadFloorCheckRead }) {
  const { current, neighbor, common_axes: axes } = data;
  return (
    <div className="space-y-2 tabular-nums">
      <StatusBadge tone="warning">Диагностика · вне подсчёта</StatusBadge>
      <h3 className="text-sm font-semibold">
        Корпус {current.grid} · этаж {current.floor}
      </h3>
      <p>
        Вид {current.view} · верх {formatElevation(current.top_mm)} м · {current.thickness_mm} мм ·
        вырезов: {current.holes}
      </p>
      <p>
        {axes && data.residual_mm !== null
          ? `Общие оси X/Y: ${axes[0]}/${axes[1]} · невязка к опоре ${number.format(data.residual_mm)} мм`
          : 'Невязка к опоре не определена'}
      </p>
      <p>
        {data.outside_count === null
          ? 'Нет сечения стен и колонн'
          : `Стены и колонны с выходом за плиту: ${data.outside_count} из ${data.vertical_count}`}
      </p>
      {data.comparison === 'no_neighbor' ? (
        <p>Смежного этажа в сборке нет. Пропуски не сравниваются.</p>
      ) : data.comparison === 'repeated_view' ? (
        <p>Этаж {neighbor?.floor} — повтор этого же плана. Независимого сравнения нет.</p>
      ) : (
        <>
          <h4 className="font-semibold">
            Сравнение с этажом {neighbor?.floor} · вид {neighbor?.view}
          </h4>
          <p>Совпадение контуров до правки (пересечение / объединение)</p>
          <p>
            Плиты: {percent(data.slab_iou)} · стены и колонны: {percent(data.vertical_iou)}
          </p>
          {neighbor && (
            <p>
              Толщина: {current.thickness_mm} → {neighbor.thickness_mm} мм · вырезы: {current.holes}{' '}
              → {neighbor.holes}
            </p>
          )}
          {data.slab_outer_delta_m2 != null && data.slab_holes_delta_m2 != null && (
            <p>
              Различия плит: внешний контур — {number.format(data.slab_outer_delta_m2)} м², вырезы
              внутри общего контура — {number.format(data.slab_holes_delta_m2)} м².
            </p>
          )}
        </>
      )}
    </div>
  );
}

interface IControlInput {
  projectId: string;
  revision: string | null;
  pageIndex: number | undefined;
  params: Pick<URLSearchParams, 'get'>;
  enabled: boolean;
  navigate: (changes: Record<string, string | null>) => void;
  pages: readonly Pick<SheetRead, 'page_index'>[];
  goToPage: (index: number, extra: Record<string, string | null>) => void;
  camera: Camera;
  page: ContentSize | null;
  viewport: () => Viewport;
}

export function useFloorCheck({
  projectId,
  revision,
  pageIndex,
  params,
  enabled,
  navigate,
  pages,
  goToPage,
  camera,
  page,
  viewport,
}: IControlInput) {
  const query = enabled ? parseFloorCheck(params, revision, pageIndex) : null;
  const view = params.get('plan');
  const sectionPage = params.get('sectionPage');
  const [selected, setSelected] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Kind[]>([]);
  const [show, setShow] = useState(true);
  const result = useQuery({
    queryKey: ['cad-building3d', projectId, 'control', query, view],
    enabled: query !== null,
    retry: false,
    staleTime: 0,
    queryFn: async () => {
      if (!query) throw new Error('Нет привязки');
      const report = unwrap(
        await readCadFloorCheck({ throwOnError: true, path: { project_id: projectId }, query }),
      );
      if (
        report.revision_id !== query.revision_id ||
        report.inputs_sha256 !== query.inputs_sha256 ||
        report.current.grid !== query.grid ||
        report.current.floor !== query.floor ||
        report.current.view !== view
      )
        throw new Error('Сборка изменилась');
      return report;
    },
  });
  const verified = result.isSuccess && !result.isFetching ? result.data : undefined;
  const wrongPage =
    !!verified && sectionPage !== null && verified.section?.page !== Number(sectionPage);
  const data = wrongPage ? undefined : verified;
  const section = data?.section;
  const candidate = !!selected && selected === data?.trial?.candidate_sha256;
  const input = candidate ? data?.trial?.layers : data?.layers;
  const layers = useMemo(() => prepare(input), [input]);
  const labels = useMemo(() => labelParts(section?.labels_norm ?? []), [section]);
  const gaps = useMemo(
    () =>
      (data?.gaps ?? []).map((gap) => ({
        ...gap,
        parts: labelParts(gap.labels_norm),
      })),
    [data?.gaps],
  );
  const painter = useMemo(
    () =>
      show && data
        ? createPlanPainter(
            sectionPage !== null
              ? [
                  {
                    style: section?.status === 'mismatch' ? styles.outside : styles.slab_delta,
                    polygons: labels,
                  },
                  { style: styles.only_here, polygons: gaps.flatMap((gap) => gap.parts) },
                ]
              : layers.filter((l) => !hidden.includes(l.kind)),
            { clear: true },
          )
        : null,
    [show, data, layers, hidden, sectionPage, section, labels, gaps],
  );
  if (!query) return null;
  const close = () =>
    navigate({
      control: null,
      publication: null,
      level: null,
      grid: null,
      plan: null,
      compare: null,
      sectionPage: null,
      trial: null,
    });
  const fit = ([x, y, u, v]: INormalizedPolygon['bounds']) => {
    if (!page) return;
    setShow(true);
    camera.fitRect(
      {
        x: x * page.width,
        y: y * page.height,
        width: (u - x) * page.width,
        height: (v - y) * page.height,
      },
      viewport(),
      10,
    );
  };
  const target = sectionPage !== null ? Number(view?.split('.')[0]) : section?.page;
  const position = target ? sheetPosition(pages, target - 1) : null;
  const back = new URLSearchParams({
    source: 'masks',
    grid: query.grid,
    level: String(query.floor),
  });
  return {
    painter,
    top: (
      <div className="flex flex-wrap items-center gap-2 border-b border-border bg-surface px-3 py-2 text-xs">
        <strong>Контроль сборки · этаж {query.floor}</strong>
        {sectionPage !== null ? (
          <strong>Разрез</strong>
        ) : (
          candidate && <strong>Пробная правка</strong>
        )}
        <Button compact aria-pressed={show} onClick={() => setShow(!show)}>
          {show ? 'Только PDF' : 'Показать наложение'}
        </Button>
        <Link
          className="ml-auto text-accent underline"
          href={`/projects/${projectId}/building3d?${back}`}
        >
          К сборке
        </Link>
        <Button compact onClick={close}>
          Закрыть контроль
        </Button>
      </div>
    ),
    side: (
      <section aria-label="Контроль сборки" className="space-y-4 overflow-auto p-4 text-xs">
        <div className="flex flex-wrap gap-2">
          {(['below', 'above'] as const).map((direction) => (
            <Button
              compact
              key={direction}
              aria-pressed={direction === query.direction}
              variant={direction === query.direction ? 'primary' : 'default'}
              onClick={() => navigate({ compare: direction })}
            >
              {direction === 'above' ? 'С этажом выше' : 'С этажом ниже'}
            </Button>
          ))}
        </div>
        {result.isError || wrongPage ? (
          <p role="alert">Не удалось проверить план. Вернитесь к сборке и обновите контуры.</p>
        ) : !data ? (
          <p role="status">Сравниваем сечения…</p>
        ) : (
          <>
            <FloorMetrics data={data} />
            {gaps.map((gap) => {
              const pos = gap.plan_page === null ? null : sheetPosition(pages, gap.plan_page - 1);
              const notes =
                data.evidence?.filter((e) => e.kind === 'gap' && e.floor === gap.floor) ?? [];
              const levels = notes.filter((e) => e.top_mm != null);
              return (
                <div key={gap.floor} className="space-y-2 border-l-2 border-amber-500 pl-2">
                  <strong>Пропущен этаж {gap.floor}</strong>
                  <p>{gap.reasons.join('; ') || 'Нет однозначной привязки исключённого плана.'}</p>
                  {pos !== null && (
                    <Link
                      target="_blank"
                      rel="noopener"
                      className="text-accent underline"
                      href={`/projects/${projectId}/workspace?revision=${query.revision_id}&page=${pos}`}
                    >
                      Проверить план · PDF {gap.plan_page}
                    </Link>
                  )}
                  {gap.plan_top_mm !== null && (
                    <p>В исключённом виде: {formatElevation(gap.plan_top_mm)} м.</p>
                  )}
                  {gap.thickness_mm.length > 0 && (
                    <p>
                      {gap.thickness_mm.length > 1 ? 'Проверить зоны толщины' : 'Толщина на плане'}:{' '}
                      {gap.thickness_mm.join(' и ')} мм.
                      {gap.thickness_mm.length === 1 &&
                        notes.length > 0 &&
                        (notes.every((e) => e.thickness_mm === gap.thickness_mm[0])
                          ? ' Совпадает с запиской.'
                          : ' Есть расхождение с запиской.')}
                    </p>
                  )}
                  {gap.axes.length > 0 && (
                    <>
                      <p>Совмещение без спорных марок:</p>
                      {gap.axes.map((a) => (
                        <p key={a.floor}>
                          Этаж {a.floor} · вид {a.view}: оси {a.common_axes.join(' × ')}, невязка{' '}
                          {a.residual_mm.toLocaleString('ru-RU', { maximumFractionDigits: 2 })} мм.
                        </p>
                      ))}
                    </>
                  )}
                  {gap.section_top_mm !== null && (
                    <>
                      <p>
                        Парные подписи между соседними этажами:{' '}
                        {formatElevation(gap.section_top_mm)} м.
                      </p>
                      {gap.plan_top_mm !== null && gap.plan_top_mm !== gap.section_top_mm && (
                        <p>Отметки плана и разреза расходятся.</p>
                      )}
                      {levels.length > 0 && (
                        <p>
                          {levels.every((e) => e.top_mm === gap.section_top_mm)
                            ? 'Отметка совпадает с запиской.'
                            : 'Отметка расходится с запиской. Проверьте источники.'}
                        </p>
                      )}
                      {sectionPage !== null && gap.parts.length > 0 && (
                        <>
                          <p>Фиолетовый — подписи для проверки пропуска.</p>
                          <FocusPart parts={gap.parts} onFit={fit} />
                        </>
                      )}
                    </>
                  )}
                  <p className="text-muted">
                    Этаж не включён в сборку. Сравнение через пропуск недоступно.
                  </p>
                </div>
              );
            })}
            <div className="space-y-2 border-t border-border pt-3">
              <h4 className="font-semibold">Разрез КР{section ? ` · PDF ${section.page}` : ''}</h4>
              {section ? (
                <>
                  <p>
                    {
                      {
                        paired: 'Парные подписи совпадают с верхом плиты.',
                        single: 'Совпала одна подпись. Проверьте вторую.',
                        source: 'Отметка уже взята или проверена по этому разрезу.',
                        mismatch: `Возможное расхождение: ${section.delta_mm} мм.`,
                        unresolved: 'Однозначная отметка не найдена.',
                      }[section.status]
                    }
                  </p>
                  {section.observed_mm !== null && (
                    <p>На разрезе: {formatElevation(section.observed_mm)} м</p>
                  )}
                  {section.interval_mm !== null && (
                    <p>Между отметками верха: {section.interval_mm} мм</p>
                  )}
                  <Button
                    compact
                    disabled={position === null}
                    onClick={() => {
                      if (position === null) return;
                      setShow(true);
                      goToPage(position - 1, {
                        sectionPage: sectionPage !== null ? null : String(section.page),
                        job: null,
                        view: null,
                      });
                    }}
                  >
                    {sectionPage !== null ? 'Вернуться на план' : 'Открыть разрез'}
                  </Button>
                  {sectionPage !== null && labels.length > 0 && (
                    <FocusPart parts={labels} onFit={fit} />
                  )}
                </>
              ) : (
                <p className="text-muted">В срезе нет привязанных подписей разреза.</p>
              )}
            </div>
            <details open={data.evidence?.some((e) => e.status === 'conflict' || e.kind === 'gap')}>
              <summary className="cursor-pointer font-semibold">
                Распознанный текст · {data.evidence?.length ?? 0}
              </summary>
              {!data.evidence?.length && <p>Однозначных ссылок не найдено.</p>}
              {data.evidence?.map((e, i) => {
                const pos = sheetPosition(pages, e.page - 1);
                const url = new URLSearchParams({
                  revision: query.revision_id,
                  page: String(pos),
                  region: e.region_id,
                  citation: e.region_id,
                });
                return (
                  <div key={`${e.region_id}:${i}`} className="mt-2 space-y-1">
                    <strong>
                      {
                        {
                          title: 'Штамп',
                          level_table: 'Таблица отметок',
                          slab_note: 'Толщина плиты',
                          gap: `Записка · этаж ${e.floor}`,
                        }[e.kind]
                      }
                    </strong>
                    <p>
                      {
                        { match: 'Совпадает', conflict: 'Расхождение', context: 'Для проверки' }[
                          e.status
                        ]
                      }{' '}
                      ·{' '}
                      {pos ? (
                        <Link
                          target="_blank"
                          rel="noopener"
                          className="text-accent underline"
                          href={`/projects/${projectId}/workspace?${url}`}
                        >
                          PDF {e.page}
                        </Link>
                      ) : (
                        `PDF ${e.page}`
                      )}
                    </p>
                    <blockquote className="border-l-2 border-border pl-2 text-muted">
                      {e.quote}
                    </blockquote>
                  </div>
                );
              })}
            </details>
            {sectionPage === null && (
              <>
                <FloorTrial
                  projectId={projectId}
                  query={query}
                  data={data}
                  candidate={candidate}
                  onRun={() => navigate({ trial: '1' })}
                  onToggle={() => {
                    setShow(true);
                    setSelected(candidate ? null : (data.trial?.candidate_sha256 ?? null));
                  }}
                  refresh={() => void result.refetch()}
                />
                <div className="space-y-2 border-t border-border pt-3">
                  <h4 className="font-semibold">
                    {candidate ? 'Кандидат' : 'Исходные слои'} · площадь в плане, м²
                  </h4>
                  {layers.map(({ kind, style, area_m2: area, polygons, clipped }) => (
                    <div key={kind}>
                      <label className="flex cursor-pointer items-center gap-2">
                        <input
                          type="checkbox"
                          checked={!hidden.includes(kind)}
                          onChange={() => {
                            setShow(true);
                            setHidden((prev) =>
                              prev.includes(kind)
                                ? prev.filter((k) => k !== kind)
                                : [...prev, kind],
                            );
                          }}
                        />
                        <span
                          className="size-2 shrink-0 rounded-sm"
                          style={{ backgroundColor: style.stroke }}
                        />
                        {style.label}
                        <span className="ml-auto tabular-nums">
                          {area > 0 && area < 0.001 ? '< 0,001' : number.format(area)}
                        </span>
                      </label>
                      {clipped && <p className="text-muted">Часть слоя за рамкой PDF.</p>}
                      {polygons.length > 0 && (
                        <FocusPart
                          key={`${view}:${query.direction}`}
                          parts={polygons}
                          onFit={(bounds) => {
                            setHidden((prev) => prev.filter((k) => k !== kind));
                            fit(bounds);
                          }}
                        />
                      )}
                    </div>
                  ))}
                </div>
              </>
            )}
            <p className="text-muted">
              Сравниваются следы конструкций в общих осях. Различия могут быть проектным решением.
              Проверьте их на исходном PDF. Высота стен и колонн условна.
            </p>
            <p className="text-muted">Срез {data.inputs_sha256.slice(0, 12)}</p>
          </>
        )}
      </section>
    ),
  };
}

function FocusPart({
  parts,
  onFit,
}: {
  parts: INormalizedPolygon[];
  onFit: (bounds: INormalizedPolygon['bounds']) => void;
}) {
  const [index, setIndex] = useState(0);
  const next = index % parts.length;
  return (
    <button
      type="button"
      className="ml-5 cursor-pointer py-1 text-accent underline"
      onClick={() => {
        const part = parts[next];
        if (part) onFit(part.bounds);
        setIndex(next + 1);
      }}
    >
      Приблизить участок {next + 1} из {parts.length}
    </button>
  );
}

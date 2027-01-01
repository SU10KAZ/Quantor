/**
 * Черновая 3D-модель тома по маскам КР: единственное место, где страница «Здание» знает поля ответа
 * `GET /projects/{id}/cad/building3d/masks/sheets`. Экран и сцена работают с `ISheetVolume`.
 */

import {
  readCadSheetBuilding,
  type CadMaskSourceRead,
  type CadSheetBuildingRead,
  type CadSheetOmittedRead,
} from '@quantor/api-client';

import { unwrap } from '@/lib/queries';

import type { Point2 } from './building3d-geometry';

type Rings = readonly (readonly Point2[])[];

/* ------------------------------------------------------------------ ответ сервера */

/** Чья система координат у вида: общая сетка здания или только свой том. */
export type SheetFrame = CadSheetBuildingRead['views'][number]['frame'];
export type SheetSlabKind = CadSheetBuildingRead['floors'][number]['slabs'][number]['kind'];

/** Поля ответа, которые нужны странице: происхождение модели она не показывает. */
export type ISheetBuildingWire = Pick<
  CadSheetBuildingRead,
  | 'revision_id'
  | 'job_id'
  | 'note'
  | 'grid_release_id'
  | 'local_previews'
  | 'plan_previews'
  | 'views_total'
  | 'views_seated'
  | 'views'
  | 'floors'
  | 'shapes_m'
  | 'verticals_m'
  | 'excluded'
  | 'slabs_m3'
  | 'verticals_m3'
  | 'beams_m3'
  | 'volume_gap_m3'
  | 'omitted_zones'
  | 'omitted_beams'
  | 'omitted_capitals'
  | 'split'
>;

/* ------------------------------------------------------------------ то, с чем работает страница */

/** Том до загрузки модели: из реестра масок проекта. */
export interface ISheetSource {
  readonly approvedPages?: string;
  readonly revisionId: string;
  readonly jobId: string;
  readonly filename: string;
  /** Имя файла без общей у всех томов части: подпись над моделью и в выборе. */
  readonly name: string;
}

export interface ISheetSlab {
  readonly kind: SheetSlabKind;
  readonly parts: readonly Rings[];
  readonly topMm: number;
  readonly thicknessMm: number;
  readonly areaM2: number;
  readonly volumeM3: number;
  /** Часть плиты посчитана на более раннем листе и в её объём не входит; `null` - повтора нет. */
  readonly repeatedM2: number | null;
}

export interface ISheetVertical {
  readonly parts: readonly Rings[];
  readonly heightMm: number;
}

/** Часть расчётного тела. У нескольких частей с одним id могут различаться обе отметки. */
export interface ISheetBeam {
  readonly id: string;
  readonly parts: readonly Rings[];
  readonly topMm: number;
  readonly bottomMm: number;
  readonly widthMm: number;
  readonly heightMm: number;
  readonly volumeM3: number;
  readonly source: string;
}

/** Вертикали этажа, поставленные ниже, чем на чертеже; объём `null` - высоты нет, сколько не хватает, неизвестно. */
export interface ISheetGap {
  readonly count: number;
  readonly volumeM3: number | null;
  readonly reason: string;
}

/** Этаж одного вида. Отметки балок заданы относительно общего нуля. */
export interface ISheetStorey {
  /** Только для просмотра. Привязан к своей опоре, в объёмы и IFC не входит. */
  readonly previewOf?: string;
  readonly key: string;
  readonly revisionId: string;
  readonly view: string;
  readonly page: number;
  /** Лист принят человеком. Только `true` - принят; нет поля - на проверке. */
  readonly sheetAccepted?: boolean;
  readonly title: string | null;
  readonly frame: SheetFrame;
  /** Как вид встал на оси, если не обычным путём. */
  readonly frameNote: string | null;
  readonly floor: number | null;
  readonly topMm: number;
  readonly slabs: readonly ISheetSlab[];
  readonly verticals: readonly ISheetVertical[];
  readonly beams: readonly ISheetBeam[];
  readonly gaps: readonly ISheetGap[];
}

/** Лист или вид, который не построен целиком или частично, с причинами сервера. */
export interface ISheetNotBuilt {
  readonly key: string;
  readonly page: number;
  /** Вид стоит в модели, не вошла часть его конструкций. */
  readonly partial: boolean;
  readonly reasons: readonly string[];
}

export interface ISheetOmission {
  readonly kind: 'zones' | 'beams' | 'capitals';
  readonly count: number;
  /** Объём тех, у кого он определён; у участка - разница с его плитой, бывает меньше нуля. */
  readonly volumeM3: number;
  /** Сколько из `count` без объёма. */
  readonly withoutVolume: number;
}

interface ISheetAmounts {
  readonly slabsM3: number | null;
  readonly verticalsM3: number | null;
  readonly beamsM3?: number | null;
}

/** Объёмы тома по решению человека о листах, м³. */
export interface ISheetSplit {
  readonly accepted: ISheetAmounts;
  readonly review: ISheetAmounts;
}

export interface ISheetPlan {
  readonly view: string;
  readonly page: number;
  readonly title: string | null;
  readonly floor: number | null;
  readonly parts: readonly Rings[];
}

export interface ISheetVolume {
  readonly previews?: readonly ISheetStorey[];
  readonly plans?: readonly ISheetPlan[];
  readonly revisionId: string;
  readonly note: string;
  /** Выпуск сетки здания: на одной сцене стоят тома только одного выпуска. */
  readonly gridReleaseId: string | null;
  readonly viewsTotal: number;
  readonly viewsSeated: number;
  readonly slabsM3: number;
  readonly verticalsM3: number;
  readonly beamsM3?: number;
  /** Сервер не разделил объёмы - `null`. */
  readonly split: ISheetSplit | null;
  /** Недостающий объём вертикалей, где он известен. */
  readonly gapM3: number;
  readonly storeys: readonly ISheetStorey[];
  readonly notBuilt: readonly ISheetNotBuilt[];
  readonly omitted: readonly ISheetOmission[];
}

/** Номер листа из ключа вида «лист», «лист.вид» или «лист.вид.корпус». */
const pageOf = (key: string): number => Number.parseInt(key, 10);

/**
 * Кольцо без повторов подряд и без замыкающей точки: маска в миллиметрах даёт по нескольку точек в одном
 * месте, на форму они не влияют, а треугольников - вдвое больше. Точка не сдвигается.
 */
const cleanRing = (ring: readonly Point2[]): readonly Point2[] => {
  const points: Point2[] = [];
  for (const point of ring) {
    const last = points.at(-1);
    if (last === undefined || last[0] !== point[0] || last[1] !== point[1]) points.push(point);
  }
  const first = points[0];
  const last = points.at(-1);
  if (points.length > 1 && first && last && first[0] === last[0] && first[1] === last[1])
    points.pop();
  return points;
};

const cleanParts = (parts: readonly Rings[]): readonly Rings[] =>
  parts.flatMap((part) => {
    const [shell, ...holes] = part.map(cleanRing);
    return shell && shell.length >= 3 ? [[shell, ...holes.filter((ring) => ring.length >= 3)]] : [];
  });

const isPoint = (point: readonly number[]): point is [number, number] =>
  point.length === 2 && point.every(Number.isFinite);

const natural = new Intl.Collator('ru', { numeric: true });

const readStoreys = (
  wire: Pick<ISheetBuildingWire, 'views' | 'floors' | 'shapes_m' | 'verticals_m'>,
  revisionId: string,
  previewOf?: string,
): ISheetStorey[] => {
  const views = new Map(wire.views.map((view) => [view.view, view]));
  // Этажи пачки ссылаются на один контур: общий массив - одна копия в памяти.
  const shapes = new Map(
    Object.entries(wire.shapes_m).map(([key, parts]) => [key, cleanParts(parts)]),
  );
  const verticals = new Map(
    Object.entries(wire.verticals_m).map(([key, items]) => [
      key,
      items.map((item) => ({ parts: cleanParts(item.polygons_m), heightMm: item.height_mm })),
    ]),
  );
  return wire.floors.map((floor, index): ISheetStorey => {
    const view = views.get(floor.view);
    return {
      key: previewOf ? `${revisionId}:preview:${previewOf}:${index}` : `${revisionId}:${index}`,
      revisionId,
      previewOf,
      view: floor.view,
      page: pageOf(floor.view),
      sheetAccepted: view?.sheet_accepted === true,
      title: view?.title ?? null,
      frame: floor.frame,
      frameNote: view?.frame_note ?? null,
      floor: floor.floor,
      topMm: floor.top_mm,
      slabs: floor.slabs.map((slab) => ({
        kind: slab.kind,
        parts: shapes.get(slab.shape) ?? [],
        topMm: slab.top_mm,
        thicknessMm: slab.thickness_mm,
        areaM2: slab.area_m2,
        volumeM3: slab.volume_m3,
        repeatedM2: slab.repeated_m2 ?? null,
      })),
      verticals: floor.verticals === null ? [] : (verticals.get(floor.verticals) ?? []),
      beams: (floor.beams ?? []).map((beam) => ({
        id: beam.id,
        parts: cleanParts(beam.polygons_m.map((part) => part.map((ring) => ring.filter(isPoint)))),
        topMm: beam.top_mm,
        bottomMm: beam.bottom_mm,
        widthMm: beam.width_mm,
        heightMm: beam.height_mm,
        volumeM3: beam.volume_m3,
        source: beam.source,
      })),
      gaps: floor.vertical_gaps.map((gap) => ({
        count: gap.count,
        volumeM3: gap.volume_gap_m3,
        reason: gap.reason,
      })),
    };
  });
};

export const toSheetVolume = (wire: ISheetBuildingWire): ISheetVolume => {
  const storeys = readStoreys(wire, wire.revision_id);
  const previews = (wire.local_previews ?? []).flatMap((group) =>
    readStoreys(group, wire.revision_id, group.reference),
  );
  // Вид на осях, но без единого тела, для человека не построен: в модели его не видно.
  const drawn = new Set([...storeys, ...previews].map((storey) => storey.view));
  const omission = (
    kind: ISheetOmission['kind'],
    { count, volume_m3, without_volume }: CadSheetOmittedRead,
  ): ISheetOmission => ({ kind, count, volumeM3: volume_m3, withoutVolume: without_volume });
  return {
    revisionId: wire.revision_id,
    note: wire.note,
    gridReleaseId: wire.grid_release_id,
    viewsTotal: wire.views_total,
    viewsSeated: wire.views_seated,
    slabsM3: wire.slabs_m3,
    verticalsM3: wire.verticals_m3,
    beamsM3: wire.beams_m3,
    split: wire.split
      ? {
          accepted: {
            slabsM3: wire.split.slabs_accepted_m3,
            verticalsM3: wire.split.verticals_accepted_m3,
            beamsM3: wire.split.beams_accepted_m3,
          },
          review: {
            slabsM3: wire.split.slabs_review_m3,
            verticalsM3: wire.split.verticals_review_m3,
            beamsM3: wire.split.beams_review_m3,
          },
        }
      : null,
    gapM3: wire.volume_gap_m3,
    storeys,
    previews,
    plans: (wire.plan_previews ?? [])
      .map(({ view, title, floor, outlines_m }) => ({
        view,
        title,
        floor,
        page: pageOf(view),
        parts: cleanParts(outlines_m),
      }))
      .filter(({ parts }) => parts.length > 0),
    notBuilt: Object.entries(wire.excluded)
      .map(([key, reasons]) => ({ key, page: pageOf(key), partial: drawn.has(key), reasons }))
      .sort((a, b) => natural.compare(a.key, b.key)),
    omitted: [
      omission('zones', wire.omitted_zones),
      omission('beams', wire.omitted_beams),
      omission('capitals', wire.omitted_capitals),
    ],
  };
};

/**
 * Выпуск сетки, на котором стоит общая сцена: у большинства загруженных томов. Геометрия другого выпуска
 * показывается отдельно, в условном положении.
 */
export const sharedRelease = (volumes: readonly ISheetVolume[]): string | null => {
  const counts = new Map<string, number>();
  for (const { gridReleaseId: id } of volumes) if (id) counts.set(id, (counts.get(id) ?? 0) + 1);
  return [...counts].reduce<[string | null, number]>(
    (best, entry) => (entry[1] > best[1] ? entry : best),
    [null, 0],
  )[0];
};

const requestSheetBuilding = async (
  projectId: string,
  revisionId: string,
  signal: AbortSignal,
): Promise<ISheetBuildingWire> =>
  unwrap(
    await readCadSheetBuilding({
      path: { project_id: projectId },
      query: { revision_id: revisionId },
      throwOnError: true,
      signal,
    }),
  );

export const readSheetVolume = async (
  projectId: string,
  source: Pick<ISheetSource, 'revisionId' | 'jobId'>,
  signal: AbortSignal,
): Promise<ISheetVolume> => {
  const wire = await requestSheetBuilding(projectId, source.revisionId, signal);
  // Реестр масок и модель обязаны быть об одной публикации: иначе причины отказов от другого разбора.
  if (wire.revision_id !== source.revisionId || wire.job_id !== source.jobId) {
    const message = 'Контуры тома изменились. Нажмите «Обновить».';
    throw Object.assign(new Error(message), { detail: { code: 'CAD_RESULT_NOT_READY', message } });
  }
  return toSheetVolume(wire);
};

/** Общее начало имён файлов до последнего разделителя: у томов одного раздела отличается только хвост. */
const commonPrefix = (names: readonly string[]): string => {
  const [first = '', ...rest] = names;
  if (rest.length === 0) return '';
  let length = first.length;
  for (const name of rest) while (!name.startsWith(first.slice(0, length))) length -= 1;
  return /^.*[\s._-]/.exec(first.slice(0, length))?.[0] ?? '';
};

/** Тома проекта по порядку имён. Сейчас - из реестра масок; появится перечень томов - заменить источник здесь. */
export const sheetSources = (
  sources: readonly (Pick<CadMaskSourceRead, 'revision_id' | 'job_id' | 'filename'> &
    Partial<Pick<CadMaskSourceRead, 'sheets'>>)[],
): ISheetSource[] => {
  const stems = sources.map((source) => source.filename.replace(/\.pdf$/i, ''));
  const prefix = commonPrefix(stems);
  return sources
    .map((source, index) => ({
      revisionId: source.revision_id,
      jobId: source.job_id,
      filename: source.filename,
      // Приёмка меняет цвет и разбивку объёмов, но не id публикации КР.
      approvedPages: (source.sheets ?? [])
        .filter((s) => s.mask_status === 'approved')
        .map((s) => s.page_index)
        .sort((a, b) => a - b)
        .join(','),
      name: stems[index]?.slice(prefix.length) || source.filename,
    }))
    .sort((a, b) => natural.compare(a.filename, b.filename));
};

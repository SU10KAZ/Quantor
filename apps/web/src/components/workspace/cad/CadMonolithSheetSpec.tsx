'use client';

import type {
  CadMonolithMaskElementRead,
  CadMonolithSheetMasksRead,
  CadMonolithSheetRead,
} from '@quantor/api-client';
import type { FC } from 'react';

import { monolithKindLabel, monolithModeLabel } from '@/components/projects/CadMonolithSection';
import {
  classifyMonolithLayer,
  MONOLITH_LAYERS,
  type MonolithLayerKey,
  viewGrids,
} from '@/lib/cad/monolith-painter';
import { formatNumber, NO_VALUE } from '@/lib/cad/view-format';

export interface ICadMonolithSheetSpecProps {
  readonly sheet: CadMonolithSheetRead;
  readonly masks?: CadMonolithSheetMasksRead | null;
  readonly masksLoading?: boolean;
  readonly masksError?: string | null;
}

const TH = 'px-[var(--s-2)] py-[var(--s-2)] text-left text-micro font-medium text-muted';
const TD = 'px-[var(--s-2)] py-[var(--s-2)] align-top tabular';
const NUM = `${TD} text-right`;

const CLASS_ORDER: readonly string[] = [
  'foundation',
  'slab',
  'side_slab',
  'slab_hole',
  'shaft_review',
  'wall',
  'core',
  'column',
  'pillar',
];

const CLASS_LABELS: Readonly<Record<string, string>> = {
  foundation: 'Фундамент',
  slab: 'Плиты',
  side_slab: 'Соседние части плит',
  slab_hole: 'Проёмы в плите',
  wall: 'Стены',
  core: 'Ядра',
  column: 'Колонны',
  pillar: 'Пилоны',
  beam: 'Балки',
  vertical: 'Вертикали без классификации',
  vertical_review: 'Вертикали на проверку',
  stair_review: 'Лестницы на проверку',
  core_candidate: 'Стены у проёмов',
  perimeter_review: 'Сложный периметр',
  review: 'Фрагменты на проверку',
  zone: 'Зоны толщины',
  unresolved_zone: 'Неоднозначные зоны',
  capital: 'Кандидаты капителей',
  frame: 'Рамки без подтверждения',
  stairs: 'Полосы ступеней',
  shaft_review: 'Возможные проёмы',
  depth_label: 'Марки толщины',
};

const SWATCH_BY_LAYER = new Map<MonolithLayerKey, string>(
  MONOLITH_LAYERS.map((layer) => [layer.key, layer.swatch]),
);

const swatchForClass = (elementClass: string): string =>
  SWATCH_BY_LAYER.get(classifyMonolithLayer(elementClass)) ?? '#059669';

export const labelForClass = (elementClass: string): string =>
  CLASS_LABELS[elementClass] ?? elementClass;

const compareClasses = (a: string, b: string): number => {
  const indexA = CLASS_ORDER.indexOf(a);
  const indexB = CLASS_ORDER.indexOf(b);
  if (indexA !== -1 && indexB !== -1) return indexA - indexB;
  if (indexA !== -1) return -1;
  if (indexB !== -1) return 1;
  return a.localeCompare(b, 'ru');
};

const statusHeadingOf = (status: string): string => {
  switch (status) {
    case 'approved':
      return 'Принят (монолит КР)';
    case 'needs_review':
      return 'На проверке (монолит КР)';
    default:
      return 'Лист размечен (монолит КР)';
  }
};

const formatElevation = (elevation: number): string => {
  const sign = elevation >= 0 ? '+' : '';
  return `отм. ${sign}${elevation.toFixed(3)}`;
};

interface ISpecRow {
  readonly key: string;
  readonly label: string;
  readonly swatch: string;
  readonly count: number | null;
  readonly areaM2: number | null;
}

const buildSpecRows = (
  sheet: CadMonolithSheetRead,
  masks: CadMonolithSheetMasksRead | null | undefined,
): readonly ISpecRow[] => {
  const countKeys = Object.keys(sheet.counts);
  const areaKeys = Object.keys(sheet.areas_m2);

  if (countKeys.length === 0 && areaKeys.length === 0 && masks && masks.elements.length > 0) {
    const grouped = new Map<string, { count: number; area: number; hasArea: boolean }>();
    for (const element of masks.elements) {
      const current = grouped.get(element.element_class) ?? {
        count: 0,
        area: 0,
        hasArea: false,
      };
      current.count += 1;
      if (
        typeof element.area_m2 === 'number' &&
        Number.isFinite(element.area_m2) &&
        element.area_m2 > 0
      ) {
        current.area += element.area_m2;
        current.hasArea = true;
      }
      grouped.set(element.element_class, current);
    }

    return Array.from(grouped.entries())
      .sort(([keyA], [keyB]) => compareClasses(keyA, keyB))
      .map(([key, item]) => ({
        key,
        label: labelForClass(key),
        swatch: swatchForClass(key),
        count: item.count > 0 ? item.count : null,
        areaM2: item.hasArea && item.area > 0 ? item.area : null,
      }));
  }

  const keys = Array.from(new Set([...countKeys, ...areaKeys])).sort(compareClasses);
  const rows: ISpecRow[] = [];

  for (const key of keys) {
    const rawCount = sheet.counts[key];
    const rawArea = sheet.areas_m2[key];
    const count =
      typeof rawCount === 'number' && Number.isFinite(rawCount) && rawCount > 0 ? rawCount : null;
    const areaM2 =
      typeof rawArea === 'number' && Number.isFinite(rawArea) && rawArea > 0 ? rawArea : null;
    if (count === null && areaM2 === null) continue;
    rows.push({
      key,
      label: labelForClass(key),
      swatch: swatchForClass(key),
      count,
      areaM2,
    });
  }

  return rows;
};

type DetailScalar = number | string;

const readScalar = (
  details: Readonly<Record<string, unknown>> | undefined,
  key: string,
): DetailScalar | null => {
  if (!details) return null;
  const value = details[key];
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (trimmed !== '') return trimmed;
  }
  return null;
};

const formatScalar = (value: DetailScalar): string =>
  typeof value === 'number' ? formatNumber(value, 0) : value;

const elementLabel = (element: CadMonolithMaskElementRead): string => {
  const mark = readScalar(element.details, 'mark');
  if (mark !== null) return String(mark);
  const name = readScalar(element.details, 'name');
  if (name !== null) return String(name);
  return element.id;
};

const formatElementParams = (details: Readonly<Record<string, unknown>> | undefined): string => {
  if (!details) return '';
  const parts: string[] = [];

  const thickness = readScalar(details, 'thickness_mm') ?? readScalar(details, 'mm');
  if (details.experimental) parts.push('Спорный периметр');
  if (details.outside) parts.push('За краем плиты');
  if (Array.isArray(details.tops)) parts.push(details.tops.join(' / '));
  if (thickness !== null) parts.push(`t = ${formatScalar(thickness)} мм`);

  const width = readScalar(details, 'width_mm');
  const length = readScalar(details, 'length_mm');
  if (width !== null && length !== null) {
    parts.push(`${formatScalar(width)}×${formatScalar(length)} мм`);
  }

  const height = readScalar(details, 'height_mm');
  if (height !== null) parts.push(`h = ${formatScalar(height)} мм`);

  const diameter = readScalar(details, 'diameter_mm');
  if (diameter !== null) parts.push(`Ø ${formatScalar(diameter)} мм`);

  const section = readScalar(details, 'section');
  const sectionMm = readScalar(details, 'section_mm');
  if (section !== null) {
    parts.push(typeof section === 'number' ? `${formatNumber(section, 0)} мм` : section);
  } else if (sectionMm !== null) {
    const text = formatScalar(sectionMm);
    parts.push(text.endsWith('мм') ? text : `${text} мм`);
  }

  return parts.join(', ');
};

interface IElementGroup {
  readonly key: string;
  readonly label: string;
  readonly swatch: string;
  readonly elements: readonly CadMonolithMaskElementRead[];
}

const groupElements = (
  elements: readonly CadMonolithMaskElementRead[],
): readonly IElementGroup[] => {
  const map = new Map<string, CadMonolithMaskElementRead[]>();
  for (const element of elements) {
    const bucket = map.get(element.element_class);
    if (bucket) {
      bucket.push(element);
    } else {
      map.set(element.element_class, [element]);
    }
  }
  return Array.from(map.entries())
    .sort(([keyA], [keyB]) => compareClasses(keyA, keyB))
    .map(([key, items]) => ({
      key,
      label: labelForClass(key),
      swatch: swatchForClass(key),
      elements: items,
    }));
};

/**
 * Инженерная спецификация обводок монолита КР на вкладке «Просмотр»:
 * шапка с метаданными листа, сводная таблица по классам элементов,
 * оси по видам и раскрываемая поэлементная расшифровка.
 */
export const CadMonolithSheetSpec: FC<ICadMonolithSheetSpecProps> = ({
  sheet,
  masks = null,
  masksLoading = false,
  masksError = null,
}) => {
  const rows = buildSpecRows(sheet, masks);
  const totalCount = rows.reduce((sum, row) => sum + (row.count ?? 0), 0);
  const rowsWithArea = rows.filter((row) => row.areaM2 !== null);
  const singleArea = rowsWithArea.length === 1 ? (rowsWithArea[0]?.areaM2 ?? null) : null;

  const metaParts: string[] = [monolithKindLabel(sheet.sheet_kind)];
  if (sheet.elevation_m !== null) {
    metaParts.push(formatElevation(sheet.elevation_m));
  }
  if (sheet.building_keys.length > 0) {
    metaParts.push(sheet.building_keys.join(', '));
  }
  metaParts.push(sheet.scale_confirmed ? 'масштаб проверен' : 'масштаб листа не подтверждён');
  metaParts.push(`режим: ${monolithModeLabel(sheet.extraction_mode)}`);

  const elementGroups = masks && masks.elements.length > 0 ? groupElements(masks.elements) : [];
  const grids = masks ? viewGrids(masks) : [];
  // Вид прочитан по схеме-ключу: на чертеже действуют оси листа, их и называем.
  const sheetAxes = masks?.region_grids?.length && !grids.length ? masks.axes : null;

  return (
    <section
      aria-label="Спецификация обводок монолита КР"
      className="flex min-w-0 flex-col gap-[var(--s-3)]"
    >
      <div className="flex flex-col gap-[var(--s-1)]">
        <p className="m-0 text-sm font-medium text-text">{statusHeadingOf(sheet.mask_status)}</p>
        {sheet.title && (
          <p className="m-0 text-xs text-text [overflow-wrap:anywhere]">{sheet.title}</p>
        )}
        <p className="m-0 text-xs text-muted">{metaParts.join(' · ')}</p>
      </div>

      {rows.length > 0 && (
        <div className="scroll-area overflow-x-auto overflow-y-hidden overscroll-x-contain overscroll-y-auto">
          <table aria-label="Спецификация обводок" className="w-full border-collapse text-xs">
            <thead>
              <tr>
                <th className={TH}>Элемент</th>
                <th className={`${TH} text-right`}>Кол-во, шт.</th>
                <th className={`${TH} text-right`}>Площадь, м²</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key} className="border-t border-border">
                  <td className={TD}>
                    <span className="inline-flex items-center gap-[var(--s-2)] text-text">
                      <span
                        aria-hidden="true"
                        className="inline-block h-[9px] w-[9px] flex-none rounded-[2px]"
                        style={{ backgroundColor: row.swatch }}
                      />
                      <span>{row.label}</span>
                    </span>
                  </td>
                  <td className={NUM}>
                    {row.count !== null ? formatNumber(row.count, 0) : NO_VALUE}
                  </td>
                  <td className={NUM}>
                    {row.areaM2 !== null ? formatNumber(row.areaM2, 2) : NO_VALUE}
                  </td>
                </tr>
              ))}
              <tr className="border-t border-border-strong font-medium">
                <td className={TD}>Всего обводок</td>
                <td className={NUM}>{totalCount > 0 ? formatNumber(totalCount, 0) : NO_VALUE}</td>
                <td className={NUM}>
                  {singleArea !== null ? formatNumber(singleArea, 2) : NO_VALUE}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      {sheetAxes && (
        <p className="m-0 text-xs">
          <strong>Оси листа</strong> — X: {Object.keys(sheetAxes.x_pt ?? {}).length}, Y:{' '}
          {Object.keys(sheetAxes.y_pt ?? {}).length}
          {masks?.mm_per_pt != null && ` · ${formatNumber(masks.mm_per_pt, 4)} мм/пт PDF`}
        </p>
      )}
      {grids.length > 0 && (
        <section className="text-xs">
          <strong>Оси по видам</strong>
          {grids.map(({ roi, building, axes, warnings, mm_per_pt, scale_source }) => (
            <div key={`${roi}:${building}`}>
              Вид {roi}
              {building ? ` · корпус ${building}` : ''} —{' '}
              {axes
                ? `X: ${Object.keys(axes.x_pt ?? {}).length}, Y: ${Object.keys(axes.y_pt ?? {}).length}`
                : 'нет сетки'}
              {mm_per_pt != null && (
                <span>
                  {' · '}
                  {formatNumber(mm_per_pt, 4)} мм/пт PDF
                  {scale_source === 'dimension_chains' ? ' по размерным цепочкам' : ' по осям'}
                </span>
              )}
              {warnings.length > 0 && <p>{warnings.join('; ')}</p>}
            </div>
          ))}
          {grids.length > 1 && <p>Масштаб проверяется отдельно для каждой сетки.</p>}
        </section>
      )}
      {masksLoading && (
        <p className="m-0 text-xs text-muted" role="status">
          Загрузка поэлементного списка…
        </p>
      )}

      {masksError && (
        <p className="m-0 text-xs text-danger" role="alert">
          Не удалось загрузить поэлементный список: {masksError}
        </p>
      )}

      {masks && masks.elements.length > 0 && (
        <details className="flex min-w-0 flex-col gap-[var(--s-2)]">
          <summary className="min-h-[32px] cursor-pointer content-center text-xs font-medium text-muted select-none max-md:min-h-[44px]">
            Поэлементно ({masks.elements.length})
          </summary>
          <div className="flex min-w-0 flex-col gap-[var(--s-3)] pt-[var(--s-2)]">
            {elementGroups.map((group) => (
              <div key={group.key} className="flex min-w-0 flex-col gap-[var(--s-1)]">
                <div className="flex items-center gap-[var(--s-2)] text-micro font-semibold text-muted uppercase">
                  <span
                    aria-hidden="true"
                    className="inline-block h-[8px] w-[8px] flex-none rounded-[2px]"
                    style={{ backgroundColor: group.swatch }}
                  />
                  <span>
                    {group.label} ({group.elements.length})
                  </span>
                </div>
                <ul className="m-0 flex list-none flex-col p-0 text-xs">
                  {group.elements.map((element) => {
                    const params = formatElementParams(element.details);
                    const hasArea =
                      typeof element.area_m2 === 'number' &&
                      Number.isFinite(element.area_m2) &&
                      element.area_m2 > 0;
                    return (
                      <li
                        key={element.id}
                        className="flex items-baseline justify-between gap-[var(--s-2)] border-t border-border py-[var(--s-1)] first:border-t-0"
                      >
                        <span className="min-w-0 text-text [overflow-wrap:anywhere]">
                          <span>{elementLabel(element)}</span>
                          {params !== '' && <span className="text-muted"> · {params}</span>}
                        </span>
                        <span className="flex-none whitespace-nowrap text-right text-muted tabular">
                          {hasArea ? formatNumber(element.area_m2, 2, 'м²') : NO_VALUE}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </div>
        </details>
      )}
    </section>
  );
};

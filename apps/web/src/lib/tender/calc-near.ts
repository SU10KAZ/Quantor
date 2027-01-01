import { lineKeyOf, lineRootOf } from './calc-line';
import type { IBuildingCalcItem, IBuildingCalcSelection } from './building-calc-layer';
import { itemsOnFloor } from './item-floors';

/**
 * «Рядом» в карточке 3D здания: другие линии под тем же щелчком (пучок в лотке, сам лоток) и кабели
 * лотка, трубы или короба по их содержимому.
 */

export interface ICalcNeighbour {
  readonly label: string;
  readonly selection: IBuildingCalcSelection;
}

/** Больше строк карточка не читается. */
const LIMIT = 12;

const polylineOf = (items: readonly IBuildingCalcItem[], at: IBuildingCalcSelection) =>
  items
    .find((item) => item.floorKey === at.floorKey && item.layer.calc_id === at.calcId)
    ?.layer.polylines.find((item) => item.id === at.id);

const exists = (items: readonly IBuildingCalcItem[], at: IBuildingCalcSelection): boolean => {
  if (at.kind === 'polyline') return polylineOf(items, at) !== undefined;
  return items.some(
    (item) =>
      item.floorKey === at.floorKey &&
      item.layer.calc_id === at.calcId &&
      item.layer.elements.some((element) => element.id === at.id),
  );
};

/** Одна запись на линию: куски одной линии - не соседи. */
const nameOf = (at: IBuildingCalcSelection): string =>
  at.kind === 'polyline' ? `${at.calcId}|${lineRootOf(at.id)}` : `${at.calcId}|${at.id}`;

const labelOf = (items: readonly IBuildingCalcItem[], at: IBuildingCalcSelection): string => {
  if (at.kind === 'element') return at.id;
  const kind = polylineOf(items, at)?.kind;
  if (kind === 'tray') return `Лоток ${lineRootOf(at.id)}`;
  return kind === 'box' ? `Короб ${lineRootOf(at.id)}` : lineRootOf(at.id);
};

/** Кабели того же этажа и расчёта, названные в содержимом выбранного. */
const contentsOf = (
  items: readonly IBuildingCalcItem[],
  at: IBuildingCalcSelection,
): IBuildingCalcSelection[] => {
  const line = at.kind === 'polyline' ? polylineOf(items, at) : undefined;
  if (line === undefined || lineKeyOf(line) === null || !line.contents?.length) return [];
  const marks = new Set(line.contents.flatMap(({ mark }) => (mark ? [mark] : [])));
  const item = items.find((i) => i.floorKey === at.floorKey && i.layer.calc_id === at.calcId);
  // Типовой лист: кусок другого этажа под тем же номером не предлагается.
  return (item ? itemsOnFloor(item.layer, item.floor ?? null).polylines : [])
    .filter((other) => other.kind === 'cable' && marks.has(lineRootOf(other.id)))
    .map((other) => ({
      floorKey: at.floorKey,
      calcId: at.calcId,
      kind: 'polyline' as const,
      id: other.id,
      joint: null,
    }));
};

export const neighboursOf = (
  items: readonly IBuildingCalcItem[],
  selection: IBuildingCalcSelection,
): ICalcNeighbour[] => {
  const { bundle = [], ...current } = selection;
  const seen = new Set([nameOf(current)]);
  const found: IBuildingCalcSelection[] = [];
  // Расчёт могли выключить после щелчка: предлагается только то, что есть в данных.
  const known = bundle.filter((at) => exists(items, at));
  for (const at of [...known, ...contentsOf(items, current)]) {
    const name = nameOf(at);
    if (seen.has(name) || found.length >= LIMIT) continue;
    seen.add(name);
    found.push(at);
  }
  // Переход к соседу не теряет остальных: в его списке есть и тот, откуда пришли.
  const all = [current, ...found];
  return found.map((at) => ({
    label: labelOf(items, at),
    selection: { ...at, bundle: all },
  }));
};

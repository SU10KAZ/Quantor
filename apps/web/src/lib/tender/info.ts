import type { CalcElement, CalcPolyline, CalcProduct } from '@quantor/api-client';

import type { IMepInfo, IMepInfoRow, IMepInfoSection } from '@/lib/cad/floor3d-mep-info';
import { formatNumber } from '@/lib/cad/view-format';

import { lengthM, type CalcPartial, type ICalcLineSummary } from './calc-line';
import type { ITenderProducts } from './products';
import { disciplineLabel, systemLabel } from './systems';

/**
 * Карточка объекта расчёта (2D и 3D) разделами: к чему относится, изделие, крышка, содержимое,
 * заполнение, фасонная деталь, крепление, откуда выбор, примечание. Чистые функции без React; в 3D
 * карточка собирается тем же видом `IMepInfo`.
 */

/** Откуда объект: действующая версия расчёта. */
export interface ITenderSource {
  readonly calcId: string;
  readonly versionId: string;
  /** Название репозитория расчёта. */
  readonly title: string;
  /** Номер версии, выданный порталом. */
  readonly number: number;
  /** Подпись версии от автора («v3»). */
  readonly label: string;
  readonly system: string;
  readonly discipline: string;
  /** База объекта перестроена после выпуска: координаты могут быть смещены. */
  readonly baseStale: boolean;
}

export type TenderObject =
  | { readonly kind: 'polyline'; readonly data: CalcPolyline }
  | { readonly kind: 'element'; readonly data: CalcElement };

/** Объект расчёта вместе с источником: то, что хранят выбор и плашка. */
export interface ITenderRef {
  readonly source: ITenderSource;
  readonly object: TenderObject;
  /** Изделия ADR-0080, раскрытые по справочнику вида; у старых расчётов пусто. */
  readonly products?: ITenderProducts | undefined;
  /** Вся линия щёлкнутого куска, если кусков или этажей несколько (3D здания). */
  readonly line?: ICalcLineSummary | undefined;
}

const KIND_LABELS: Readonly<Record<string, string>> = {
  route: 'Трасса',
  jumper: 'Перемычка',
  riser: 'Стояк',
  leadin: 'Подводка',
  cable: 'Кабель',
  tray: 'Лоток',
  duct: 'Воздуховод',
  pipe: 'Труба',
  box: 'Огнезащитный короб',
};

const ELEMENT_LABELS: Readonly<Record<string, string>> = {
  fitting: 'Фасонина',
  valve: 'Арматура',
  sleeve: 'Гильза',
  terminal: 'Прибор',
  equipment: 'Оборудование',
  support: 'Крепление',
};

/** Подтипы приборов ЭОМ и СС (`docs/tender-exchange/01-format.md`); незнакомый показывается как есть. */
const SUBTYPE_LABELS: Readonly<Record<string, string>> = {
  panel: 'Щит',
  luminaire: 'Светильник',
  sign: 'Указатель',
  socket: 'Розетка',
  switch: 'Выключатель',
  junction_box: 'Коробка',
  bonding_box: 'Коробка уравнивания потенциалов',
  detector: 'Извещатель или датчик',
  camera: 'Видеокамера',
  reader: 'Считыватель',
  speaker: 'Громкоговоритель',
  sounder: 'Оповещатель',
  module: 'Модуль',
  meter: 'Прибор учёта',
  lock: 'Замок',
  button: 'Кнопка',
  damper: 'Клапан',
  outlet: 'Вывод',
  network: 'Оборудование связи',
  hanger: 'Подвес',
  bracket: 'Кронштейн',
  console: 'Консоль',
};

const BASIS_LABELS: Readonly<Record<CalcProduct['basis'], string>> = {
  project: 'по проекту',
  working_docs: 'по рабочей документации',
  norm: 'по норме',
  calc: 'по расчёту',
  assumption: 'принято',
};

const positive = (value: number | null | undefined): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;

const rowOf = (label: string, value: string): IMepInfoRow => ({ label, value });

/** Подпись версии: «№3 v3». */
export const versionTitle = (source: Pick<ITenderSource, 'number' | 'label'>): string =>
  `№${source.number} ${source.label}`.trim();

const sectionRow = (
  shape: string | null | undefined,
  dn: number | null | undefined,
  w: number | null | undefined,
  h: number | null | undefined,
): IMepInfoRow | null => {
  if (shape === 'rect' || (shape == null && positive(w) && positive(h))) {
    return positive(w) && positive(h) ? rowOf('Сечение', `${w}×${h} мм`) : null;
  }
  return positive(dn) ? rowOf('Диаметр', `Ø ${dn} мм`) : null;
};

const metres = (value: number): string => formatNumber(value, 2, 'м');

const PARTIAL_NOTES: Readonly<Record<Exclude<CalcPartial, 'pending'>, string>> = {
  loading: ' (загружены не все этажи)',
  hidden: ' (показаны не все этажи)',
};

/** Откуда и куда, затем длина куска или, если линия из нескольких, - длины всей линии. */
const lengthRows = (line: CalcPolyline, whole: ICalcLineSummary | undefined): IMepInfoRow[] => {
  if (whole === undefined) return [rowOf('Длина', metres(lengthM(line.pts)))];
  const { route, single, totalM, floorM, floors, partial } = whole;
  const pending = partial === 'pending';
  const total = pending ? 'считаем…' : `${metres(totalM)}${partial ? PARTIAL_NOTES[partial] : ''}`;
  return [
    ...(route ? [rowOf('Откуда', route.from), rowOf('Куда', route.to)] : []),
    ...(single
      ? [rowOf('Длина', total)]
      : [
          rowOf('Вся линия', total),
          rowOf('На этом этаже', metres(floorM)),
          rowOf('Этажи', pending ? 'считаем…' : floors),
        ]),
  ];
};

const sourceRows = (source: ITenderSource): IMepInfoRow[] => [
  rowOf('Расчёт', source.title),
  rowOf('Версия', versionTitle(source)),
  rowOf('Раздел', disciplineLabel(source.discipline)),
  rowOf('Система', systemLabel(source.system)),
  ...(source.baseStale ? [rowOf('База', 'устарела: вид перестроен после выпуска')] : []),
];

/** Размер из справочника: без разделителя разрядов, дробная часть - через запятую. */
const size = (value: number): string => String(value).replace('.', ',');

const optionalRow = (label: string, value: string | null | undefined): IMepInfoRow[] =>
  value ? [rowOf(label, value)] : [];

const mmRow = (label: string, value: number | null | undefined): IMepInfoRow[] =>
  positive(value) ? [rowOf(label, formatNumber(value, 2, 'мм'))] : [];

/** Характеристики изделия; `sized` - габарит объекта уже показан, повторять его незачем. */
const productRows = (product: CalcProduct, sized: boolean): IMepInfoRow[] => {
  const rows = fieldRows(product, sized);
  // Свойство, уже показанное полем изделия, второй раз не выводится.
  const shown = new Set(rows.map((row) => row.label));
  const props = (product.props ?? []).filter((prop) => !shown.has(prop.name));
  return [...rows, ...props.map((prop) => rowOf(prop.name, prop.value))];
};

const fieldRows = (product: CalcProduct, sized: boolean): IMepInfoRow[] => [
  ...optionalRow('Материал', product.material),
  ...optionalRow('Покрытие', product.coating),
  ...mmRow('Толщина металла или стенки', product.thickness_mm),
  ...(!sized && positive(product.w_mm) && positive(product.h_mm)
    ? [rowOf('Размеры', `${size(product.w_mm)}×${size(product.h_mm)} мм`)]
    : []),
  ...mmRow('Наружный диаметр', product.od_mm),
  ...mmRow('Внутренний диаметр', product.id_mm),
  ...mmRow('Шаг перекладин', product.pitch_mm),
  ...optionalRow('Артикул', product.article),
  ...optionalRow('Изготовитель', product.maker),
];

const basisRows = (product: CalcProduct): IMepInfoRow[] => [
  rowOf('Основание', BASIS_LABELS[product.basis] ?? product.basis),
  rowOf('Источник', product.source),
];

const section = (
  title: string,
  rows: readonly IMepInfoRow[],
  extra: Pick<IMepInfoSection, 'items' | 'warning'> = {},
): IMepInfoSection[] => (rows.length > 0 || extra.items?.length ? [{ title, rows, ...extra }] : []);

const namedSection = (title: string, product: CalcProduct | null | undefined): IMepInfoSection[] =>
  product ? section(title, [rowOf('Изделие', product.title), ...productRows(product, false)]) : [];

const percent = (value: number): string => formatNumber(value, 1, '%');

const fillSection = (line: CalcPolyline): IMepInfoSection[] => {
  const { fill_pct: fill, fill_limit_pct: limit } = line;
  if (typeof fill !== 'number') return [];
  const value = typeof limit === 'number' ? `${percent(fill)} из ${percent(limit)}` : percent(fill);
  return section(
    'Заполнение',
    [rowOf(typeof limit === 'number' ? 'Заполнено из предела' : 'Заполнено', value)],
    typeof limit === 'number' && fill > limit ? { warning: 'Предел заполнения превышен' } : {},
  );
};

const contentLine = ({ product, mark, count }: ITenderProducts['contents'][number]): string =>
  `${product.title}${mark ? `, линия ${mark}` : ''} - ${count} шт.`;

const elementSizeRows = (element: CalcElement): IMepInfoRow[] => {
  if (element.type === 'support') {
    return [...mmRow('Длина планки', element.w_mm), ...mmRow('До плиты или стены', element.h_mm)];
  }
  if (positive(element.w_mm) && positive(element.length_mm) && positive(element.h_mm)) {
    return [rowOf('Размеры', `${element.w_mm}×${element.length_mm}×${element.h_mm} мм`)];
  }
  const row = sectionRow(null, element.dn_mm, element.w_mm, element.h_mm);
  return row === null ? [] : [row];
};

export interface ITenderInfoOptions {
  /** Номер вершины `pts` с фасонной деталью рядом с точкой щелчка. */
  readonly joint?: number | null | undefined;
}

const card = (title: string, sections: readonly IMepInfoSection[]): IMepInfo => ({
  title,
  rows: sections.flatMap((item) => item.rows),
  sections,
});

/** Карточка объекта расчёта. */
export const tenderInfo = (ref: ITenderRef, options: ITenderInfoOptions = {}): IMepInfo => {
  const { source, object, products } = ref;
  const product = products?.product ?? null;
  const about: IMepInfoRow[] = [...sourceRows(source), rowOf('Объект', object.data.id)];
  const note = object.data.note ? [rowOf('Примечание', object.data.note)] : [];
  const basis = product ? basisRows(product) : [];

  if (object.kind === 'polyline') {
    const line = object.data;
    const kind = KIND_LABELS[line.kind];
    if (kind !== undefined) about.push(rowOf('Вид', kind));
    if (line.mark) about.push(rowOf('Марка', line.mark));
    if (line.apt) about.push(rowOf('Квартира', line.apt));
    if (line.laid_in) about.push(rowOf('Где лежит', line.laid_in));
    about.push(...lengthRows(line, ref.line));
    const geometry = sectionRow(line.shape, line.dn_mm, line.w_mm, line.h_mm);
    // Наружный диаметр изделия точнее условного диаметра линии: одна строка вместо двух.
    const own = geometry !== null && !(geometry.label === 'Диаметр' && positive(product?.od_mm));
    const joint =
      options.joint === null || options.joint === undefined
        ? undefined
        : products?.joints.find((item) => item.at === options.joint);
    const inside = (products?.contents ?? []).map(contentLine);
    return card(product?.title ?? kind ?? 'Трасса', [
      ...section('К чему относится', about),
      ...section('Изделие', [
        ...(own ? [geometry] : []),
        ...(product ? productRows(product, own) : []),
      ]),
      ...namedSection('Крышка', products?.cover),
      ...section('Внутри', [], inside.length > 0 ? { items: inside } : {}),
      ...fillSection(line),
      ...namedSection('Фасонная деталь', joint?.product),
      ...section(
        'Крепление',
        products?.clip
          ? [rowOf('Изделие', products.clip.title), ...mmRow('Шаг', line.clip_step_mm)]
          : [],
      ),
      ...section('Откуда выбор', basis),
      ...section('Примечание', note),
    ]);
  }

  const element = object.data;
  if (element.subtype) about.push(rowOf('Тип', SUBTYPE_LABELS[element.subtype] ?? element.subtype));
  if (element.mark) about.push(rowOf('Марка', element.mark));
  if (element.apt) about.push(rowOf('Квартира', element.apt));
  const sizes = elementSizeRows(element);
  return card(product?.title ?? ELEMENT_LABELS[element.type] ?? 'Элемент', [
    ...section('К чему относится', about),
    ...section('Изделие', [...sizes, ...(product ? productRows(product, sizes.length > 0) : [])]),
    ...section('Откуда выбор', basis),
    ...section('Примечание', note),
  ]);
};

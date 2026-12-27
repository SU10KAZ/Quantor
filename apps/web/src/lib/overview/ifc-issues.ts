import type { CadFloorSheetRead } from '@quantor/api-client';
import type { ISheetVolume } from '@/lib/cad/sheet-building';
import { sheetRefOfPage, type ISheetRef } from '@/lib/cad/sheet-places';
import { sheetKey } from './floor-groups';

export const labels = {
  missing: 'Нет геометрии вида',
  partial: 'Часть не вошла',
  failed: 'Ошибка',
  review: 'На проверке',
  idle: 'Без расчёта',
  running: 'В работе',
};
type Kind = keyof typeof labels;
const steps: Record<Kind, string> = {
  missing: 'Проверьте границы вида, масштаб и отметку. Повторите построение контуров.',
  partial: 'Проверьте отмеченные конструкции и пересоберите модель.',
  failed:
    'Откройте ошибку расчёта. Проверьте масштаб по известному размеру и повторите расчёт листа.',
  review: 'Сверьте контуры с PDF, исправьте расхождения и подтвердите проверенные элементы.',
  idle: 'Если это нужный план, запустите расчёт. Справочные листы можно пропустить.',
  running: 'Дождитесь расчёта и проверьте результат.',
};
export interface IIfcIssue extends ISheetRef {
  file: string;
  title: string;
  kind: Kind;
  reasons: string[];
  action: string;
}
type Volume = Pick<ISheetVolume, 'revisionId' | 'notBuilt'> & {
  storeys: readonly Pick<ISheetVolume['storeys'][number], 'page' | 'gaps'>[];
};

const advice = (kind: Kind, reasons: string[]) => {
  const reason = reasons.join(' ');
  if (/схема «.*без контуров/i.test(reason))
    return 'Выделите область схемы без контуров, проверьте масштаб и постройте контуры заново. Затем проверьте высоты до следующей плиты.';
  if (/высот|над стеной|над колонной/i.test(reason))
    return 'Сверьте высоты по разрезу и отметке верхней плиты. Проверьте, есть ли перекрытие над каждой стеной и колонной.';
  if (/масштаб/i.test(reason)) return 'Откалибруйте вид по известному размеру и пересчитайте лист.';
  if (/без отметки/i.test(reason))
    return 'Укажите высотную отметку вида по чертежу и пересоберите модель.';
  if (/осей|осям|сетка|сетке/i.test(reason))
    return 'Сопоставьте оси вида с сеткой здания и проверьте совмещение.';
  if (reasons.length && reasons.every((r) => /на проверке у человека/i.test(r)))
    return steps.review;
  return steps[kind];
};

// У нескольких видов одной страницы общий переход. Причины сохраняем даже для принятого листа.
export const ifcIssues = (
  sheets: readonly CadFloorSheetRead[],
  names: ReadonlyMap<string, string>,
  volume?: Volume | null,
  filename?: string,
): IIfcIssue[] => {
  const byPage = new Map<number, { missing: boolean; reasons: Set<string> }>();
  const add = (page: number, missing: boolean, reasons: string[]) => {
    if (!Number.isInteger(page) || page < 1) return;
    const info = byPage.get(page) ?? { missing: false, reasons: new Set<string>() };
    info.missing ||= missing;
    for (const reason of reasons) info.reasons.add(reason);
    byPage.set(page, info);
  };
  for (const v of volume?.notBuilt ?? [])
    add(
      v.page,
      !v.partial || v.reasons.some((r) => /схема «.*без контуров/i.test(r)),
      v.reasons.map((r) => (v.key.includes('.') ? 'Вид ' + v.key + ' · ' + r : r)),
    );
  for (const s of volume?.storeys ?? [])
    for (const gap of s.gaps) add(s.page, false, [gap.reason + ' · ' + gap.count + ' шт.']);
  const rows = new Map<string, IIfcIssue>();
  for (const sheet of sheets) {
    if (filename !== undefined && sheet.revision_id !== volume?.revisionId) continue;
    if (sheet.state === 'done' && !byPage.has(sheet.page_index + 1)) continue;
    const kind = sheet.state === 'done' ? 'partial' : sheet.state;
    rows.set(sheetKey(sheet), {
      ...sheet,
      kind,
      title: sheet.title ?? '',
      file: filename ?? names.get(sheet.document_id) ?? 'Документ PDF',
      reasons: [],
      action: steps[kind],
    });
  }
  if (volume)
    for (const [page, info] of byPage) {
      const ref = sheetRefOfPage(volume.revisionId, page);
      const key = sheetKey(ref);
      const row = rows.get(key);
      const reasons = [...info.reasons];
      const kind = info.missing ? 'missing' : 'partial';
      rows.set(key, {
        ...ref,
        kind,
        title: row?.title ?? '',
        file: filename ?? row?.file ?? 'Том КР',
        reasons,
        action: advice(kind, reasons),
      });
    }
  const priority = (r: IIfcIssue) =>
    Object.keys(labels).indexOf(r.kind) +
    (r.kind === 'partial' && r.reasons.every((x) => /на проверке у человека/i.test(x)) ? 0.5 : 0);
  return [...rows.values()].sort(
    (a, b) =>
      priority(a) - priority(b) ||
      a.file.localeCompare(b.file, 'ru', { numeric: true }) ||
      a.page_index - b.page_index,
  );
};

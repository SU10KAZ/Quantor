import type { CadMonolithSheetMasksRead, CadMonolithSheetRead } from '@quantor/api-client';
import { maskRect } from './mask-review';
import type { NormalizedRect } from '@/lib/viewer/coordinates';
import { ifcGuide } from './ifc-guide';
import { reviewSteps } from './manual-mask-review';

export interface IQuestion {
  key: string;
  step: number | null;
  title: string;
  hint: string;
  id?: string;
  frame?: number;
}

type QuestionSheet = Pick<
  CadMonolithSheetRead,
  'page_index' | 'revision_id' | 'guide_progress' | 'review_frames'
>;
type Answers = Readonly<Record<string, number>>;

export const answersOf = (sheet: QuestionSheet, snapshot?: string): Answers => {
  const saved = sheet.guide_progress;
  return saved && saved.snapshot_id === snapshot ? saved.answers : {};
};

export function openFrames(sheet: Pick<QuestionSheet, 'review_frames'>) {
  const seen = new Set<string>();
  return (sheet.review_frames ?? []).flatMap((frame, i) => {
    const signature = JSON.stringify([
      frame.snapshot_id,
      frame.bbox_norm,
      frame.comment.trim(),
      [...(frame.edge_ids ?? [])].sort(),
    ]);
    if (frame.resolved || seen.has(signature)) return [];
    seen.add(signature);
    return [{ frame, i }];
  });
}

function targetPrompt(reason: unknown) {
  switch (reason) {
    case 'no_own_label':
      return 'Нашли размеры именно этой балки?';
    case 'labels_conflict':
      return 'Удалось однозначно определить сечение?';
    case 'opening_mark':
    case 'opening_unconfirmed':
    case 'missing_opening':
      return 'Проём на PDF и в модели совпадает?';
    case 'edge_cut':
    case 'sheet_cut':
      return 'Граница элемента совпадает с PDF?';
    case 'no_height':
      return 'Высота балки подтверждена чертежом?';
    case 'open_end':
      return 'Конец балки совпадает с опорой?';
    default:
      return 'Контур верен?';
  }
}

// Номера рамок в публикации неизменны. Пометка, оставленная в ответ, не создаёт
// второй вопрос до следующей публикации. Приёмка всё равно перечислит все открытые рамки.
export function questions(
  masks: CadMonolithSheetMasksRead | null | undefined,
  sheet: QuestionSheet,
  snapshot?: string,
): IQuestion[] {
  if (!masks || masks.page_index !== sheet.page_index || masks.revision_id !== sheet.revision_id)
    return [];
  const stops: IQuestion[] = [];
  const flags = new Set(Object.values(answersOf(sheet, snapshot)));
  openFrames(sheet).forEach(({ frame, i }) => {
    if (flags.has(i + 1)) return;
    stops.push({
      key: 'frame:' + i,
      step: null,
      frame: i,
      title: 'Замечание №' + (i + 1) + ' устранено?',
      hint: frame.comment,
    });
  });
  ifcGuide(masks).forEach(({ title, hint, targets }, step) => {
    stops.push({ key: 'step:' + step, step, title: title + ' · Всё совпадает с PDF?', hint });
    for (const target of targets) {
      stops.push({
        key: 'mask:' + target.index,
        step,
        id: target.id,
        title: target.cause + ' · ' + targetPrompt(masks.elements[target.index]?.details?.reason),
        hint: target.detail,
      });
    }
  });
  stops.push({
    key: 'finish',
    step: reviewSteps.length,
    title: 'Принять контуры листа?',
    hint: 'Для пересчёта тома придётся вернуть лист на проверку.',
  });
  return stops;
}

export const unanswered = (stops: readonly IQuestion[], answers: Answers, skip?: string) =>
  stops.find((q) => q.key !== 'finish' && q.key !== skip && answers[q.key] === undefined);

// Рамка того же элемента на повёрнутой странице. Не выбираем наугад одноимённый контур.
export function targetBox(
  data: CadMonolithSheetMasksRead | null | undefined,
  id?: string,
): NormalizedRect | null {
  if (!id || !data) return null;
  const matches = data.elements.filter((el) => el.id === id);
  const el = matches[0];
  if (
    !el ||
    matches.some(
      (m) =>
        m.details?.view !== el.details?.view ||
        JSON.stringify(m.polygons_pt) !== JSON.stringify(el.polygons_pt),
    )
  )
    return null;
  const rect = maskRect(data, el);
  if (!rect) return null;
  const { x, y, width, height } = rect;
  const box: NormalizedRect = [
    Math.max(0, x),
    Math.max(0, y),
    Math.min(1, x + width),
    Math.min(1, y + height),
  ];
  return box.every(Number.isFinite) && box[2] > box[0] && box[3] > box[1] ? box : null;
}

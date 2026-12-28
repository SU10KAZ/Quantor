import type { CadFirstRunDocumentRead, CadFirstRunRead } from '@quantor/api-client';

import type { SheetState } from '@/lib/cad/sheet-state';
import { DOCUMENTS_FORMS, plural, SHEETS_FORMS } from '@/lib/format';

/**
 * Экран первого запуска: что показать по ответу сервера. Чисел сам не считает и времени не обещает:
 * сервер его не знает.
 */

type DocumentState = CadFirstRunDocumentRead['state'];

/** Документы, у которых листов расчёта не будет: ждать от них нечего. */
const SETTLED: ReadonlySet<DocumentState> = new Set(['excluded', 'no_plans']);
/** Планы ещё не определены: нули в счётчиках здесь значат «неизвестно». */
const UNKNOWN: ReadonlySet<DocumentState> = new Set([
  'reading',
  'file_failed',
  'finding_plans',
  'plans_unknown',
]);
const WORKING: ReadonlySet<DocumentState> = new Set(['reading', 'finding_plans', 'running']);

/** Идёт ли что-нибудь само: только тогда есть что опрашивать. */
export const isWorking = (run: CadFirstRunRead): boolean =>
  run.documents.some(({ state }) => WORKING.has(state));

/**
 * Первый запуск - пока нет ни одного построенного листа, а потом до конца расчёта, если проверка ещё
 * не началась. Принят хоть один лист - человек уже работает, ему нужна обычная сводка.
 */
export const isFirstRun = (run: CadFirstRunRead): boolean => {
  if (run.plans_done > 0) return false;
  if (run.documents.every(({ state }) => SETTLED.has(state))) return false;
  return run.plans_built === 0 || isWorking(run);
};

export interface IFirstRunHeading {
  readonly title: string;
  readonly note: string;
}

/** Заголовок говорит, что происходит сейчас; «Считаем» - только когда листы и правда считаются. */
export const firstRunHeading = (run: CadFirstRunRead): IFirstRunHeading => {
  const has = (state: DocumentState): boolean => run.documents.some((item) => item.state === state);
  if (run.plans_running > 0) {
    return {
      title: 'Считаем листы',
      note:
        run.plans_built > 0
          ? 'Первые листы готовы, их уже можно проверять'
          : 'Готовые листы появятся здесь, страницу можно закрыть',
    };
  }
  if (has('reading')) return { title: 'Читаем файлы', note: 'Страницу можно закрыть' };
  if (has('finding_plans')) return { title: 'Ищем планы', note: 'Страницу можно закрыть' };
  if (has('plans_unknown')) {
    return { title: 'Файлы загружены', note: 'Найдите в них планы этажей, чтобы начать расчёт' };
  }
  if (has('idle')) return { title: 'Планы найдены', note: 'Расчёт ещё не запущен' };
  if (has('needs_scale') || has('needs_rerun')) {
    return { title: 'Нужен масштаб', note: 'Без него лист не посчитать' };
  }
  return { title: 'Листы не посчитались', note: 'Откройте документ, чтобы увидеть причину' };
};

export type StepStatus = 'done' | 'current' | 'next';

export interface IFirstRunStep {
  readonly key: 'files' | 'plans' | 'contours' | 'review';
  readonly title: string;
  readonly note: string;
  readonly status: StepStatus;
}

const count = (value: number, forms: typeof SHEETS_FORMS | typeof DOCUMENTS_FORMS): string =>
  `${value} ${plural(value, forms)}`;

const plansNote = (run: CadFirstRunRead): string => {
  const unknown = run.documents.some(({ state }) => UNKNOWN.has(state));
  if (!unknown) return `${count(run.plans_total, SHEETS_FORMS)} из ${run.pages_total}`;
  return run.plans_total > 0 ? `Пока ${count(run.plans_total, SHEETS_FORMS)}` : 'Ещё не искали';
};

/** Четыре шага. Пройденным шаг считает сервер (`step`), интерфейс только подписывает. */
export const firstRunSteps = (run: CadFirstRunRead): readonly IFirstRunStep[] => {
  const steps = [
    {
      key: 'files',
      title: 'Файлы загружены',
      note:
        run.documents_ready < run.documents_total
          ? `Прочитано ${run.documents_ready} из ${run.documents_total}`
          : count(run.documents_total, DOCUMENTS_FORMS),
    },
    {
      key: 'plans',
      title: 'Планы найдены',
      note: run.documents.some(({ state }) => state === 'finding_plans') ? 'Ищем' : plansNote(run),
    },
    {
      key: 'contours',
      title: 'Строим контуры',
      note:
        run.plans_total > 0 ? `${run.plans_built} из ${count(run.plans_total, SHEETS_FORMS)}` : '—',
    },
    { key: 'review', title: 'Ваша проверка', note: 'Принять или исправить' },
  ] as const;
  const at = run.step === 'done' ? steps.length : steps.findIndex(({ key }) => key === run.step);
  return steps.map((step, index) => ({
    ...step,
    status: index < at ? 'done' : index === at ? 'current' : 'next',
  }));
};

const SHEET_STATES: Readonly<Partial<Record<DocumentState, SheetState>>> = {
  file_failed: 'failed',
  reading: 'running',
  finding_plans: 'running',
  running: 'running',
  needs_scale: 'failed',
  needs_rerun: 'failed',
  failed: 'failed',
  review: 'review',
  done: 'done',
};

/** Каким из пяти значков отметить документ; остальное - «не посчитан». */
export const markStateOf = ({ state }: Pick<CadFirstRunDocumentRead, 'state'>): SheetState =>
  SHEET_STATES[state] ?? 'idle';

const PLANS_FORMS = ['план', 'плана', 'планов'] as const;

/** «12 планов»; пока планы не определены - прочерк, а не ноль. */
export const documentPlans = (document: CadFirstRunDocumentRead): string => {
  if (UNKNOWN.has(document.state)) return '—';
  if (SETTLED.has(document.state) && document.plans_total === 0) return '';
  return `${document.plans_total} ${plural(document.plans_total, PLANS_FORMS)}`;
};

/** Что человек может сделать с документом прямо из строки; `null` - ничего не нужно. */
export type DocumentAction =
  | { readonly kind: 'scale'; readonly label: string }
  /** Открыть обработку документа: запуск, повтор и причина ошибки живут в ней. */
  | { readonly kind: 'details'; readonly label: string };

export const documentAction = ({
  state,
  scale_sheet: sheet,
}: Pick<CadFirstRunDocumentRead, 'state' | 'scale_sheet'>): DocumentAction | null => {
  switch (state) {
    case 'needs_scale':
      return sheet ? { kind: 'scale', label: 'Указать масштаб' } : null;
    case 'needs_rerun':
      return { kind: 'details', label: 'Посчитать заново' };
    case 'idle':
      return { kind: 'details', label: 'Посчитать' };
    case 'failed':
    case 'file_failed':
      return { kind: 'details', label: 'Что случилось' };
    default:
      return null;
  }
};

/** Единственная главная кнопка экрана. */
export type FirstRunAction =
  | { readonly kind: 'review' }
  | { readonly kind: 'find-plans' }
  | { readonly kind: 'compute'; readonly documentId: string };

export const firstRunAction = (
  run: CadFirstRunRead,
  { canReview, canUpload }: { readonly canReview: boolean; readonly canUpload: boolean },
): FirstRunAction | null => {
  if (run.plans_review > 0 && canReview) return { kind: 'review' };
  if (!canUpload) return null;
  if (run.documents.some(({ state }) => state === 'finding_plans')) return null;
  if (run.documents.some(({ state }) => state === 'plans_unknown')) return { kind: 'find-plans' };
  const idle = run.documents.find(({ state }) => state === 'idle');
  return idle ? { kind: 'compute', documentId: idle.document_id } : null;
};

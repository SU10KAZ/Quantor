import type { SheetGroup } from '@/lib/sheet-status';

export type SheetActionKind = 'accept' | 'check' | 'compute' | 'problem';

export interface ISheetAction {
  readonly kind: SheetActionKind;
  readonly label: string;
  /** Почему кнопка сейчас недоступна; `null` - доступна. */
  readonly blocked: string | null;
}

interface ISheetActionInput {
  /** Состояние листа; `null` - ещё не прочитано. */
  readonly group: SheetGroup | null;
  /** Решение по листу; `null` - решать нечего: открыт прежний расчёт или вида нет. */
  readonly approval: {
    readonly blocked: string | null;
    /** Есть следующий непроверенный лист. */
    readonly hasNext: boolean;
    /** На листе несколько видов: принимается показанный. */
    readonly several: boolean;
  } | null;
  readonly canApprove: boolean;
  /** Сверка листа КР не пройдена; `blocked` - почему её не начать; `null` - сверка не нужна. */
  readonly check: { readonly blocked: string | null; readonly running: boolean } | null;
  /** Роль и экран позволяют запустить расчёт. */
  readonly canCompute: boolean;
}

const PROBLEM: ISheetAction = { kind: 'problem', label: 'Что случилось', blocked: null };

/**
 * Главная кнопка листа - ровно одна или ни одной. Принятому листу она не нужна: у него тихие
 * «Вернуть на проверку» и «Следующий лист». Лист с ошибкой принимают по построенному виду: сервер
 * не смотрит, что упало после него.
 */
export const sheetActionOf = ({
  group,
  approval,
  canApprove,
  check,
  canCompute,
}: ISheetActionInput): ISheetAction | null => {
  if (group === 'failed' && (approval === null || !canApprove)) return PROBLEM;
  if (group === 'rest')
    return canCompute ? { kind: 'compute', label: 'Посчитать лист', blocked: null } : null;
  if ((group !== 'review' && group !== 'failed') || !canApprove) return null;
  if (check) {
    // Шаги уже идут в панели: там своя кнопка «дальше», вторая сбивала бы.
    return check.running
      ? null
      : { kind: 'check', label: 'Проверить лист', blocked: check.blocked };
  }
  if (approval === null) return null;
  const what = approval.several ? 'Принять вид' : approval.hasNext ? 'Принять' : 'Принять лист';
  return {
    kind: 'accept',
    label: approval.hasNext ? `${what} и дальше` : what,
    blocked: approval.blocked,
  };
};

/** «Что случилось» второй кнопкой: главная - приёмка, или вид уже принят, а ошибка осталась. */
export const sheetProblemOf = (
  group: SheetGroup | null,
  action: ISheetAction | null,
): ISheetAction | null => (group === 'failed' && action?.kind !== 'problem' ? PROBLEM : null);

import { GEOMETRY_ISSUE_LABELS, geometryIssueOf } from '@/lib/geometry-issues';

/**
 * Понятное сообщение по коду доменной ошибки.
 *
 * Портал показывает причину, а не «что-то пошло не так»: у калибровки причин отказа
 * ровно несколько, и каждая означает разное действие пользователя.
 */
export const describeScaleError = (error: unknown): string => {
  const code =
    typeof error === 'object' && error !== null && 'detail' in error
      ? ((error as { detail?: { code?: string } }).detail?.code ?? '')
      : '';

  switch (code) {
    case 'SCALE_SEGMENT_TOO_SHORT':
      return 'Отрезок слишком короткий — поставьте точки дальше друг от друга.';
    case 'SCALE_GEOMETRY_REQUIRED':
      return 'Геометрия страницы ещё не извлечена: масштаб пока не к чему привязать.';
    case 'PERMISSION_DENIED':
      return 'Недостаточно прав, чтобы задать масштаб.';
    case 'NOT_FOUND':
      return 'Лист не найден.';
    default:
      return 'Не удалось сохранить масштаб. Попробуйте ещё раз.';
  }
};

/** Понятное сообщение по коду доменной ошибки обмера. */
export const describeTakeoffError = (error: unknown): string => {
  const code =
    typeof error === 'object' && error !== null && 'detail' in error
      ? ((error as { detail?: { code?: string } }).detail?.code ?? '')
      : '';

  switch (code) {
    case 'MEASUREMENT_VERSION_CONFLICT':
      return 'Измерение изменил кто-то другой. Обновите лист и повторите правку.';
    case 'VALIDATION_FAILED':
      return 'Геометрия не подходит выбранной строке обмера.';
    case 'GEOMETRY_INVALID': {
      // Контур не сохранён: площади у такой фигуры нет. Сказать, что именно не так, — иначе
      // непонятно, какую вершину двигать.
      const issue = geometryIssueOf(error);
      return `Контур не сохранён: ${issue ? GEOMETRY_ISSUE_LABELS[issue] : 'он не годится для площади'}.`;
    }
    case 'TAKEOFF_NAME_TAKEN':
      return 'Строка с таким названием в проекте уже есть — в том числе в архиве.';
    case 'PERMISSION_DENIED':
      return 'Недостаточно прав для обмера.';
    case 'NOT_FOUND':
      return 'Строка обмера или лист не найдены.';
    default:
      return 'Не удалось сохранить обмер. Попробуйте ещё раз.';
  }
};

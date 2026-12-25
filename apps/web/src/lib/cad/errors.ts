import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

import { calibrationPagesOf, calibrationRequiredText } from './sheets';

/** Тексты кодов CAD-контура; остальные коды — из общего словаря портала. */
const CAD_MESSAGES: Readonly<Record<string, string>> = {
  JOB_NOT_RETRYABLE: 'Этот отказ повтором не чинится.',
  CAD_INPUT_INVALID: 'PDF не подходит для преобразования в CAD.',
  CAD_PARAMS_INVALID: 'Параметры преобразования вне контракта: проверьте выбор страниц.',
  CAD_INPUT_LIMIT_EXCEEDED: 'PDF превышает пределы преобразования: выберите меньше страниц.',
  CAD_CALIBRATION_REQUIRED: calibrationRequiredText([]),
  CAD_AUTO_SCALE_UNCONFIRMED:
    'Масштаб листа не подтверждён размерами чертежа — откалибруйте лист вручную и преобразуйте заново.',
  CAD_ENGINE_FAILED: 'Движок CAD не выдал проверенный результат.',
  CAD_ENGINE_UNAVAILABLE: 'Движок CAD не установлен или не прошёл проверку.',
  CAD_RESULT_NOT_READY: 'Результат преобразования ещё не готов.',
  CAD_OPEN_REMARKS: 'Есть открытые замечания: закройте их или отметьте проверенными.',
  CAD_ALREADY_DECIDED: 'Решение по этому виду уже принято.',
  CAD_VIEW_NOT_APPROVED: 'Вид не одобрен: сначала одобрите его.',
  CAD_SHEET_IS_SECTION: 'Лист — разрез: 3D не строится. Разрез даёт отметки и высоты этажей.',
  CAD_ROUTES_NOT_ACCEPTED: 'Трассы не приняты: 3D DXF доступен после принятия.',
  CAD_MEP_NOT_BUILT: 'Трассы для этого вида не построены: генератор не нашёл решения.',
  CAD_ALREADY_REVOKED: 'Это решение уже отозвано.',
  CAD_ROUTES_ACCEPTED: 'По этому одобрению приняты трассы: сначала отзовите принятие.',
  CAD_VIEW_APPROVAL_REVOKED: 'Одобрение вида отозвано: одобрите вид заново.',
  CAD_ELEVATION_NOT_FOUND:
    'Отметка пола не найдена в документации: задайте отметку и высоту вручную.',
  CAD_FLOOR_HEIGHT_NOT_FOUND:
    'Высота этажа не определена по документации: задайте отметку и высоту вручную.',
  CAD_WALLS_NOT_READY: 'Конструкции вида ещё не посчитаны.',
  CAD_WALLS_BUSY: 'Конструкции этого вида уже считаются.',
  CAD_ZONES_NOT_EMPTY:
    'На листе есть зоны, созданные или правленные человеком либо неизвестного происхождения: ' +
    'автоматическая разметка их не заменяет. Удалите зоны листа и запустите разметку снова.',
  CAD_JOB_SUPERSEDED: 'Задание заменено новым: сменилась версия генератора.',
  CAD_ZONES_BUSY: 'Разметка зон уже идёт.',
  CAD_FINISH_TEMPLATE_NAME_TAKEN: 'Шаблон с таким названием уже есть в проекте.',
  CAD_FINISH_ROOM_TYPE_TAKEN: 'Один из типов помещений уже назначен другому шаблону.',
  CAD_ROOF_TEMPLATE_NAME_TAKEN: 'Состав кровли с таким названием уже есть в проекте.',
  CAD_ROOF_OUTDATED: 'Расчёт листа обновился: проверьте участки заново.',
  CAD_STYLE_PROFILE_VERSION_CONFLICT:
    'Профиль изменился, пока вы смотрели предпросмотр — сделайте предпросмотр заново.',
  CAD_STYLE_PREVIEW_NOT_READY: 'Предпросмотр ещё не готов или не дал профиля: принять нечего.',
  CAD_RECOMPUTE_SAME_PARAMS: 'Те же отметка, высота и версия генератора: результат не изменится.',
};

/**
 * Коды, которые у задания этапа значат своё: сервер отдаёт один и тот же код разным заданиям
 * (выход CLI 2 - «вход не подошёл», 3 - «решения нет»). У авторазметки зон «решения нет» - это
 * «квартиры на плане не найдены», а не «трассы не построены»; «вход не подошёл» - привязка
 * PDF к DXF не прошла проверку либо лист пересчитали после постановки задания, а не «PDF не
 * подходит». Записаны только значения, проверенные на ответах сервера (объект 346).
 */
const STAGE_MESSAGES: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  cad_zones: {
    CAD_MEP_NOT_BUILT: 'Квартиры на плане не найдены (нет марок помещений).',
    CAD_INPUT_INVALID: 'CAD не совпал с PDF листа: повторите разметку или разметьте вручную.',
  },
};

/**
 * Текст кода с учётом задания этапа (`job_type`): сначала значение кода у этого этапа, затем
 * общий текст кода.
 */
export const cadStageCodeText = (jobType: string | null | undefined, code: string): string =>
  (jobType ? STAGE_MESSAGES[jobType]?.[code] : undefined) ?? cadCodeText(code);

/** Текст отказа API для показа: код CAD, затем общий словарь, затем сообщение сервера. */
export const cadErrorText = (error: unknown): string => {
  const code = extractCode(error);
  if (code === 'CAD_CALIBRATION_REQUIRED') {
    return calibrationRequiredText(calibrationPagesOf(error));
  }
  return CAD_MESSAGES[code] ?? errorMessage(code, extractMessage(error));
};

/** Текст по готовому коду (например, `error_code` попытки). */
export const cadCodeText = (code: string): string => CAD_MESSAGES[code] ?? errorMessage(code);

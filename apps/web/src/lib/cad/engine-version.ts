/**
 * Состояние контуров относительно действующих правил расчёта: сравнение строгим равенством строк, без догадок о порядке версий.
 */

export interface IEngineVersionInput {
  /** Версия, построившая контуры; `null` — достоверных данных нет. */
  readonly built: string | null | undefined;
  /** Версия, закреплённая на сервере сейчас. */
  readonly current: string | null | undefined;
  /** Когда построены маски (ISO). */
  readonly builtAt?: string | null;
}

export interface IEngineVersionLabel {
  readonly state: 'current' | 'stale' | 'unknown';
  readonly text: string;
  /** Номера версий - для всплывающей подсказки: на самом экране их не пишем. */
  readonly hint?: string;
}

/** Подсказка с версией расчёта; версии нет - подсказки нет. */
export const versionHint = (version: string | null | undefined): string | undefined =>
  version ? `Версия расчёта ${version}` : undefined;
/** `cad_monolith.v0.20` → `v0.20`; незнакомый формат показывается целиком. */
export const shortEngineVersion = (version: string): string =>
  /\.(v\d[\w.-]*)$/.exec(version)?.[1] ?? version;

const dateText = (iso: string | null | undefined): string | null => {
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString('ru-RU') : null;
};

export const engineVersionLabel = ({
  built,
  current,
  builtAt,
}: IEngineVersionInput): IEngineVersionLabel => {
  const now = current ? shortEngineVersion(current) : null;
  if (!built) {
    const date = dateText(builtAt);
    return {
      state: 'unknown',
      text: date ? `Контуры от ${date}` : 'Версия расчёта неизвестна',
      hint:
        (date ? `Контуры от ${date}. ` : '') +
        ['Версия расчёта неизвестна', now && `сейчас ${now}`].filter(Boolean).join(', '),
    };
  }
  const name = `Посчитано версией ${shortEngineVersion(built)}`;
  if (!now) {
    return {
      state: 'unknown',
      text: 'Актуальность не проверена',
      hint: `${name}, действующая версия недоступна`,
    };
  }
  return built === current
    ? { state: 'current', text: 'Расчёт актуален', hint: name }
    : { state: 'stale', text: 'Доступен пересчёт', hint: `${name}, сейчас ${now}` };
};

/**
 * Метка версии движка у обводок: сравнение строгим равенством строк, без догадок о порядке версий.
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
}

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
    const details = [date && `маски от ${date}`, now && `сейчас ${now}`].filter(Boolean).join(', ');
    return {
      state: 'unknown',
      text: ['Версия неизвестна', details].filter(Boolean).join(' · '),
    };
  }
  const name = `Движок ${shortEngineVersion(built)}`;
  if (!now) return { state: 'unknown', text: `${name} · действующая версия недоступна` };
  return built === current
    ? { state: 'current', text: `${name} · актуально` }
    : { state: 'stale', text: `${name} · устарело, сейчас ${now}` };
};

import type { FC } from 'react';

import { Button } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import type { ISheetVolumeState } from '@/lib/cad/sheet-building-queries';
import { cubicMetres } from '@/lib/cad/sheet-building-text';
import { extractMessage } from '@/lib/errors';

interface ISheetBuildingVolumesProps {
  readonly volumes: readonly ISheetVolumeState[];
  /** Выключенные в общей сцене тома. */
  readonly off: ReadonlySet<string>;
  /** Том, открытый отдельно в своих осях. */
  readonly solo: string | null;
  /** Выпуск сетки здания, на котором стоит общая сцена. */
  readonly release: string | null;
  readonly frame: 'building' | 'volume';
  readonly onOff: (next: ReadonlySet<string>) => void;
  readonly onSolo: (revisionId: string | null, frame?: 'building' | 'volume') => void;
}

const NOTE = 'text-xs text-muted';
/** Ноль здесь - не объём, а отсутствие тел: ни одной конструкции этого вида том не поставил. */
const builtText = (value: number): string => (value > 0 ? cubicMetres(value) : 'не построены');

const Row: FC<
  Omit<ISheetBuildingVolumesProps, 'volumes'> & { state: ISheetVolumeState; single: boolean }
> = ({
  single,
  state: { source, volume, loading, error, retry },
  off,
  solo,
  release,
  frame,
  onOff,
  onSolo,
}) => {
  const id = source.revisionId;
  const onGrid = volume?.storeys.some((storey) => storey.frame === 'building') ?? false;
  const shared = onGrid && release !== null && volume?.gridReleaseId === release;
  const available = Boolean(volume?.storeys.length);
  const ownStoreys = volume?.storeys.filter((storey) => storey.frame === 'volume') ?? [];
  const own = new Set(ownStoreys.map((storey) => storey.view)).size;
  const ownReasons = [...new Set(ownStoreys.flatMap((storey) => storey.frameNote ?? []))];
  const toggle = () => {
    const next = new Set(off);
    if (!next.delete(id)) next.add(id);
    onOff(next);
  };
  return (
    <li className="border-t border-border px-[var(--s-5)] py-1 first:border-t-0">
      <label className="flex min-h-11 cursor-pointer items-center gap-3">
        <input
          type="checkbox"
          className="size-5 shrink-0 accent-accent"
          checked={solo === null ? available && !off.has(id) : solo === id}
          disabled={!available || solo !== null}
          onChange={toggle}
        />
        <span className="min-w-0 font-medium [overflow-wrap:anywhere]" title={source.filename}>
          {source.name}
        </span>
      </label>
      <div className="grid gap-1 pb-2 pl-8">
        {loading && <p className={NOTE}>Загружаем…</p>}
        {!loading && error && (
          <>
            <p role="alert" className="text-xs text-danger [overflow-wrap:anywhere]">
              {extractMessage(error) ?? cadErrorText(error)}
            </p>
            <Button className="justify-self-start" onClick={() => void retry()}>
              Повторить
            </Button>
          </>
        )}
        {volume && (
          <>
            <p className={NOTE}>
              Виды на осях: {volume.viewsSeated} из {volume.viewsTotal}
            </p>
            <p className="text-xs tabular">
              Плиты {builtText(volume.slabsM3)} · стены и колонны {builtText(volume.verticalsM3)}
              {volume.beamsM3 !== undefined && ` · балки ${builtText(volume.beamsM3)}`}
            </p>
            {Boolean(volume.beamsM3) && (
              <p className={NOTE}>Включено полное сечение балок. Общий бетон вычтен из плит.</p>
            )}
          </>
        )}
        {onGrid && !shared && (
          <p className="text-xs text-warning">
            Показан отдельно на другом выпуске сетки здания. Нажмите «Обновить» в меню «Ещё».
          </p>
        )}
        {own > 0 && (
          <>
            <p className={NOTE}>
              {single && !onGrid
                ? `В осях тома показано видов: ${own}.`
                : `Не привязано к сетке здания видов: ${own}. Показаны отдельно в осях тома.`}
            </p>
            {ownReasons.map((reason) => (
              <p key={reason} className="text-xs text-muted [overflow-wrap:anywhere]">
                {reason}
              </p>
            ))}
          </>
        )}
        {own > 0 && onGrid && (
          <Button
            className="justify-self-start"
            onClick={() => onSolo(id, solo === id && frame === 'building' ? 'volume' : 'building')}
          >
            {solo === id && frame === 'building'
              ? 'Показать в осях тома'
              : 'Показать на сетке здания'}
          </Button>
        )}
        {available && (!single || !!volume?.previews?.length || (own > 0 && onGrid)) && (
          <Button
            className="justify-self-start"
            aria-pressed={solo === id}
            onClick={() => onSolo(solo === id ? null : id)}
          >
            {solo === id
              ? 'Назад к зданию'
              : own > 0 && onGrid
                ? 'Показать в осях тома'
                : volume?.previews?.length
                  ? 'Только основная сетка'
                  : 'Открыть отдельно'}
          </Button>
        )}
      </div>
    </li>
  );
};

/** Тома черновика: включение в сцене, ход загрузки, объёмы сервера и виды в своих осях. */
export const SheetBuildingVolumes: FC<ISheetBuildingVolumesProps> = ({ volumes, ...rest }) => {
  const { off, solo, onOff } = rest;
  const all = volumes.map(({ source }) => source.revisionId);
  // Сетка у проекта одна, поэтому оговорки сервера у томов обычно совпадают.
  const notes = new Set(volumes.flatMap(({ volume }) => volume?.note ?? []));
  return (
    <>
      {volumes.length > 1 && (
        <div className="flex gap-2 border-b border-border px-[var(--s-3)] py-1">
          <Button
            variant="ghost"
            disabled={solo !== null || off.size === 0}
            onClick={() => onOff(new Set())}
          >
            Включить все
          </Button>
          <Button
            variant="ghost"
            disabled={solo !== null || off.size === all.length}
            onClick={() => onOff(new Set(all))}
          >
            Выключить все
          </Button>
        </div>
      )}
      <ul aria-label="Тома">
        {volumes.map((state) => (
          <Row
            key={state.source.revisionId}
            single={volumes.length === 1}
            state={state}
            {...rest}
          />
        ))}
      </ul>
      <div className="grid gap-2 border-t border-border px-[var(--s-5)] py-3 text-xs text-muted">
        {[...notes].map((note) => (
          <p key={note} className="[overflow-wrap:anywhere]">
            {note}
          </p>
        ))}
        <p>
          Для измерений на разных сетках откройте нужный том отдельно. Чего нет в модели и в объёмах
          — в строке «Не построено видов» под карточкой. Схема без контуров и непостроенная рамка
          одного листа могут считаться в «из» дважды.
        </p>
      </div>
    </>
  );
};

import type { FC } from 'react';

import { Button } from '@/components/ui';
import { formatElevation } from '@/lib/cad/building3d-geometry';
import { MASK_BEAM_COLOR } from '@/lib/cad/building-viewer-colors';
import type { ScenePlan } from '@/lib/cad/building-viewer-geometry';
import type { SheetKind } from '@/lib/cad/sheet-building-plan';

import { ModelColors, planTones } from './ModelColors';
import { ReviewMark } from './SheetBuildingStorey';
import { modelSelect } from './model-select';

const KINDS: readonly (readonly [SheetKind, string])[] = [
  ['slab', 'Плиты'],
  ['foundation', 'Фундаменты'],
  ['vertical', 'Стены и колонны'],
  ['beam', 'Балки'],
];
/** Шаг ползунка среза, мм. */
const CUT_STEP = 100;

/** `undefined` - все этажи, `null` - этажи, которым сервер не назвал номер. */
export type FloorChoice = number | null | undefined;

interface ISheetBuildingFiltersProps {
  readonly plan: ScenePlan | null;
  readonly hasBeams: boolean;
  readonly reviewSheets: number;
  readonly kinds: ReadonlySet<SheetKind>;
  readonly onKinds: (next: ReadonlySet<SheetKind>) => void;
  /** Номера этажей сцены по возрастанию; `null` - есть этажи без номера. */
  readonly floors: readonly (number | null)[];
  readonly floor: FloorChoice;
  readonly onFloor: (next: FloorChoice) => void;
  /** Низ и верх сцены, мм. */
  readonly range: readonly [number, number] | null;
  readonly cutMm: number | null;
  readonly onCut: (next: number | null) => void;
}

/** Срез по высоте, один этаж, виды конструкций и цвета черновика. */
export const SheetBuildingFilters: FC<ISheetBuildingFiltersProps> = ({
  plan,
  hasBeams,
  reviewSheets,
  kinds,
  onKinds,
  floors,
  floor,
  onFloor,
  range,
  cutMm,
  onCut,
}) => {
  const low = range ? Math.ceil(range[0] / CUT_STEP) * CUT_STEP : 0;
  const high = range ? Math.ceil(range[1] / CUT_STEP) * CUT_STEP : 0;
  const cutText = cutMm === null ? 'без среза' : `ниже ${formatElevation(cutMm)} м`;
  return (
    <div className="grid gap-4 px-[var(--s-5)] py-[var(--s-4)]">
      <div>
        <label className="flex flex-wrap justify-between gap-x-3">
          <span className="font-medium">Срез по высоте</span>
          <span className="tabular text-muted">{cutText}</span>
          <input
            type="range"
            className="h-[44px] w-full cursor-pointer touch-pan-y accent-accent"
            min={low}
            max={high}
            step={CUT_STEP}
            value={Math.min(cutMm ?? high, high)}
            disabled={range === null}
            aria-valuetext={cutText}
            onChange={(event) => {
              const value = Number(event.target.value);
              onCut(value >= high ? null : value);
            }}
          />
        </label>
        {cutMm !== null && (
          <Button variant="ghost" onClick={() => onCut(null)}>
            Убрать срез
          </Button>
        )}
      </div>
      <label className="grid gap-2">
        <span className="font-medium">Этаж</span>
        <select
          className={`${modelSelect} w-full max-lg:min-h-[44px]`}
          value={floor === undefined ? 'all' : String(floor)}
          onChange={({ target: { value } }) =>
            onFloor(value === 'all' ? undefined : value === 'null' ? null : Number(value))
          }
        >
          <option value="all">Все этажи</option>
          {floors.map((item) => (
            <option key={String(item)} value={String(item)}>
              {item === null ? 'Номер этажа не определён' : `Этаж ${item}`}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="m-0 min-w-0 border-0 p-0">
        <legend className="p-0 font-medium">Конструкции</legend>
        {KINDS.filter(([kind]) => kind !== 'beam' || hasBeams).map(([kind, title]) => (
          <label
            key={kind}
            className="flex min-h-[44px] cursor-pointer items-center gap-[var(--s-3)] lg:min-h-[34px]"
          >
            <input
              type="checkbox"
              className="size-5 shrink-0 accent-accent"
              checked={kinds.has(kind)}
              onChange={() => {
                const next = new Set(kinds);
                if (!next.delete(kind)) next.add(kind);
                onKinds(next);
              }}
            />
            {title}
            {kind === 'beam' && plan?.floors.some((item) => item.maskBeams?.length) && (
              <span
                aria-hidden="true"
                className="size-3 shrink-0 rounded-sm"
                style={{ backgroundColor: MASK_BEAM_COLOR }}
              />
            )}
          </label>
        ))}
      </fieldset>
      <div className="border-t border-border pt-3 text-xs">
        {reviewSheets > 0 && <ReviewMark>Листы на проверке</ReviewMark>}
        <ModelColors tones={planTones(plan)} labels={{ slab: 'Плиты и фундаменты' }} />
      </div>
    </div>
  );
};

/** Место колонки этажей и подписей на «Обзоре» в пикселях. */

export interface ISize {
  readonly width: number;
  readonly height: number;
}

/** Этаж по высоте колонки. */
export interface FloorSpan {
  readonly top: number;
  readonly bottom: number;
}

export interface IColumnLayout {
  /** Этажи снизу вверх. */
  readonly spans: readonly FloorSpan[];
  readonly columnX: number;
  /** Откуда идут выноски: правый край колонки. */
  readonly barX: number;
  readonly labelX: number;
  readonly labelWidth: number;
}

/** Подпись - кнопка: ниже 44 пикселей в неё не попасть пальцем. */
export const LABEL_HEIGHT = 46;
export const COLUMN_WIDTH = 28;
/** От колонки до подписей - место выносок. */
const LEADER_GAP = 28;
const PAD = 8;
const MAX_STEP = 36;
const MAX_LABEL = 230;

export const columnLayout = ({ width, height }: ISize, floors: number): IColumnLayout => {
  const step = Math.min(MAX_STEP, Math.max(0, height - PAD * 2) / Math.max(1, floors));
  const top = (height - step * floors) / 2;
  const labelWidth = Math.max(0, Math.min(MAX_LABEL, width - PAD * 2 - COLUMN_WIDTH - LEADER_GAP));
  // Колонка с подписями стоит посередине как одно целое.
  const columnX = Math.max(PAD, (width - COLUMN_WIDTH - LEADER_GAP - labelWidth) / 2);
  return {
    spans: Array.from({ length: floors }, (_, index) => ({
      top: top + (floors - 1 - index) * step,
      bottom: top + (floors - index) * step,
    })),
    columnX,
    barX: columnX + COLUMN_WIDTH,
    labelX: columnX + COLUMN_WIDTH + LEADER_GAP,
    labelWidth,
  };
};

/** Середина участка этажей. */
export const anchorOf = (spans: readonly FloorSpan[], from: number, to: number): number | null => {
  const own = spans.slice(from, to + 1);
  if (own.length === 0) return null;
  return (
    (Math.min(...own.map((span) => span.top)) + Math.max(...own.map((span) => span.bottom))) / 2
  );
};

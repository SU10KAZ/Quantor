/**
 * Жесты касанием над чертежом: один палец двигает лист, два - масштабируют, короткое касание - щелчок.
 *
 * Мышь выбирает по нажатию, палец - по отпусканию: в момент касания ещё не известно, это выбор,
 * панорама или первый палец щипка. Состояние вне React: событий касания столько же, сколько кадров
 * (ADR-0004).
 */

export interface ITouchPoint {
  readonly x: number;
  readonly y: number;
}

export type TouchStep =
  | { readonly kind: 'none' }
  | { readonly kind: 'pan'; readonly dx: number; readonly dy: number }
  | {
      readonly kind: 'pinch';
      /** Сдвиг середины между пальцами с прошлого события. */
      readonly dx: number;
      readonly dy: number;
      /** Середина между пальцами: вокруг неё меняется масштаб. */
      readonly center: ITouchPoint;
      readonly factor: number;
    };

/** Дрожание пальца, которое ещё считается касанием, CSS-пиксели. */
export const TOUCH_SLOP = 10;

const NONE: TouchStep = { kind: 'none' };

const middle = (a: ITouchPoint, b: ITouchPoint): ITouchPoint => ({
  x: (a.x + b.x) / 2,
  y: (a.y + b.y) / 2,
});

const distance = (a: ITouchPoint, b: ITouchPoint): number => Math.hypot(a.x - b.x, a.y - b.y);

export class TouchGesture {
  private readonly points = new Map<number, ITouchPoint>();
  private start: ITouchPoint | null = null;
  private moved = false;

  get active(): boolean {
    return this.points.size > 0;
  }

  has(id: number): boolean {
    return this.points.has(id);
  }

  /** Новый палец. Второй палец отменяет щелчок: после щипка ничего не выбирается. */
  down(id: number, point: ITouchPoint): void {
    if (this.points.size === 0) {
      this.start = point;
      this.moved = false;
    } else {
      this.moved = true;
    }
    this.points.set(id, point);
  }

  move(id: number, point: ITouchPoint): TouchStep {
    const previous = this.points.get(id);
    if (!previous) return NONE;

    if (this.points.size >= 2) {
      const [first, second] = [...this.points.keys()];
      // Третий палец в жесте не участвует: иначе середина прыгала бы.
      if (id !== first && id !== second) return NONE;
      const other = this.points.get(id === first ? second! : first!)!;
      const before = middle(previous, other);
      const after = middle(point, other);
      const spread = distance(previous, other);
      this.points.set(id, point);
      return {
        kind: 'pinch',
        dx: after.x - before.x,
        dy: after.y - before.y,
        center: after,
        factor: spread > 0 ? distance(point, other) / spread : 1,
      };
    }

    // До порога лист стоит, а порог в сдвиг не теряется: точка отсчёта остаётся прежней.
    if (!this.moved && this.start && distance(point, this.start) <= TOUCH_SLOP) return NONE;
    this.moved = true;
    this.points.set(id, point);
    return { kind: 'pan', dx: point.x - previous.x, dy: point.y - previous.y };
  }

  /** Палец снят. Точка касания - если это был щелчок, иначе `null`. */
  up(id: number): ITouchPoint | null {
    if (!this.points.delete(id)) return null;
    const tap = this.points.size === 0 && !this.moved ? this.start : null;
    if (this.points.size === 0) this.start = null;
    return tap;
  }

  /** Система забрала жест (`pointercancel`): щелчка нет. */
  cancel(id: number): void {
    this.moved = true;
    this.up(id);
  }
}

/** Палец или перо: указывают прямо на лист, поэтому допуски у них шире, чем у мыши. */
export const isDirectPointer = (event: { readonly pointerType: string }): boolean =>
  event.pointerType === 'touch' || event.pointerType === 'pen';

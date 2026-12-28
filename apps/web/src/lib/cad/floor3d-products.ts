import type { CalcProduct } from '@quantor/api-client';

/**
 * Изделия кабельных трасс в геометрии расчёта (ADR-0080): в трассах 3D ключи изделий уже раскрыты в
 * объекты справочника вида (`CalcProduct`). Размеры паспортные, в обмер не входят.
 */

/** Что лежит в лотке, трубе или коробе. */
export interface IRouteContent {
  readonly product: CalcProduct;
  readonly count: number;
  readonly mark?: string | null;
}

/** Фасонная деталь: `at` - номер вершины `pts`. */
export interface IRouteJoint {
  readonly at: number;
  readonly product: CalcProduct;
}

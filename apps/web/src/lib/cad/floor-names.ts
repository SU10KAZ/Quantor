import { formatElevation } from './building3d-geometry';

const COPY_NOTE = / \(по листу «.*»\)$/;
const NUMBERED = /^([-−]?\d+) эт\.$/;

/**
 * Имя этажа для узкого списка: корпус назван над ним, поэтому «К9 · С3 · 5 эт. (по листу «5, 7 эт.»)»
 * становится «5 этаж». Прочие имена сервера не меняются.
 */
export const shortFloorName = (label: string, group: string | null | undefined): string => {
  const prefix = `${group} · `;
  const own = (group && label.startsWith(prefix) ? label.slice(prefix.length) : label).replace(
    COPY_NOTE,
    '',
  );
  const number = NUMBERED.exec(own)?.[1];
  return number === undefined ? own : `${number.replace('-', '−')} этаж`;
};

/** Отметка для чтения: «+45,000», «−3,200», «0,000». */
export const elevationText = (mm: number): string =>
  formatElevation(mm).replace('.', ',').replace('-', '−');

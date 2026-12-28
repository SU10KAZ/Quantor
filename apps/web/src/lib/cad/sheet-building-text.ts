/** Подписи черновика здания по листам. */

const cubic = new Intl.NumberFormat('ru-RU', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

export const cubicMetres = (value: number): string => `${cubic.format(value)} м³`;
export const squareMetres = (value: number): string => `${cubic.format(value)} м²`;

/** «Лист 12 · вид 2» по ключу «12.2»; ключ вида может нести и корпус: «12.2.К1». */
export const sheetName = (key: string): string => {
  const [page = key, view, ...rest] = key.split('.');
  return [`Лист ${page}`, view && `вид ${view}`, ...rest].filter(Boolean).join(' · ');
};

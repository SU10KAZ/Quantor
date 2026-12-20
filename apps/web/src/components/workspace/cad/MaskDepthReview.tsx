import type { CadMonolithSheetMasksRead } from '@quantor/api-client';

import { formatElevation } from '@/lib/cad/building3d-geometry';

interface Props {
  groups: NonNullable<CadMonolithSheetMasksRead['depth_groups']>;
  conflict: CadMonolithSheetMasksRead['depth_conflict'];
  selected?: number;
  locate: (index: number | null) => void;
}

export function MaskDepthReview({ groups, conflict, selected, locate }: Props) {
  return (
    <details className="min-w-0">
      <summary className="cursor-pointer font-semibold">
        Толщина и отметки ({groups.length}){conflict && ' · есть расхождения'}
      </summary>
      <p className="my-2 text-muted">
        Выберите марку, чтобы приблизить её на PDF. Сверьте границы плиты и подписи этажей. Отметки
        указаны в метрах.
      </p>
      {selected !== undefined && (
        <button
          type="button"
          className="mb-2 min-h-8 text-accent underline"
          onClick={() => locate(null)}
        >
          Показать весь лист
        </button>
      )}
      <div className="grid max-h-64 gap-1 overflow-y-auto">
        {groups.map(({ thickness_mm, owners, rows, nearby }, index) => {
          const marks = nearby.filter(
            (mark) =>
              !rows.some(
                (row) =>
                  row.top_mm === mark.top_mm &&
                  row.bounds_pt.every((p, i) => p === mark.bounds_pt[i]),
              ),
          );
          return (
            <button
              type="button"
              key={index}
              aria-current={index === selected ? 'true' : undefined}
              className="min-h-11 rounded border border-border p-2 text-left [overflow-wrap:anywhere] hover:bg-surface-muted aria-current:border-accent aria-current:bg-surface-muted"
              onClick={() => locate(index)}
            >
              <strong>
                №{index + 1} · {thickness_mm} мм
              </strong>
              {owners.length === 1 ? (
                ` · контур ${owners[0]}`
              ) : (
                <span className="text-warning">
                  {owners.length
                    ? ` · несколько контуров: ${owners.join(', ')}`
                    : ' · контур не определён'}
                </span>
              )}
              {rows.map(({ labels, top_mm }, i) => (
                <span className="block" key={i}>
                  {labels.length === 1
                    ? `Этаж ${labels[0]?.[0]}`
                    : labels.length
                      ? `Номера рядом: ${labels.map(([n]) => n).join(', ')}`
                      : 'Без номера этажа'}
                  {' · '}
                  {formatElevation(top_mm)}
                </span>
              ))}
              {marks.length > 0 && (
                <span className="block text-warning">
                  Рядом без привязки: {marks.map((m) => formatElevation(m.top_mm)).join(', ')}
                </span>
              )}
              {!rows.length && !marks.length && (
                <span className="block text-warning">Отметка не найдена</span>
              )}
            </button>
          );
        })}
      </div>
    </details>
  );
}

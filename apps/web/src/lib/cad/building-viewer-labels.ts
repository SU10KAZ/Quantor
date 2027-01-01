import * as THREE from 'three';

import type { IViewerGroupLabel } from './building-viewer-geometry';

/**
 * Подписи групп над зданием («Весь объект»): HTML-плашки поверх холста, положение - проекция точки
 * сцены на экран при каждой отрисовке. Спрайты с текстом пришлось бы перерисовывать под тему и шрифт;
 * плашка красится классами токенов. Элементы живут в `host` и событий мыши не ловят.
 */

const LABEL_CLASS =
  'pointer-events-none absolute top-0 left-0 z-10 max-w-[200px] truncate rounded-[var(--radius-sm)] border border-border bg-surface/90 px-[var(--s-3)] py-[var(--s-1)] text-xs font-medium whitespace-nowrap text-text';

/** Плашка здания, не поставленного на объект: пунктирная рамка, вторая строка - пометка. */
const NOTE_CLASS = 'border-dashed';

export interface IGroupLabels {
  /** Новый набор подписей; прежние убираются. */
  set: (labels: readonly IViewerGroupLabel[]) => void;
  /** Ставит плашки по камере; `shiftOf` - подъём этажа при разнесении, м. */
  update: (
    camera: THREE.Camera,
    width: number,
    height: number,
    shiftOf: (floorKey: string) => number,
  ) => void;
  dispose: () => void;
}

export const createGroupLabels = (host: HTMLElement): IGroupLabels => {
  let items: { label: IViewerGroupLabel; element: HTMLDivElement; title: Text }[] = [];
  const point = new THREE.Vector3();

  const clear = (): void => {
    for (const item of items) item.element.remove();
    items = [];
  };

  return {
    set: (labels) => {
      clear();
      // При наложении первой остаётся подпись с предупреждением.
      const ordered = labels.some((label) => label.note && label.compactText)
        ? [...labels].sort((a, b) => Number(!!b.note) - Number(!!a.note))
        : labels;
      items = ordered.map((label) => {
        const element = document.createElement('div');
        element.className = label.note === undefined ? LABEL_CLASS : `${LABEL_CLASS} ${NOTE_CLASS}`;
        if (label.compactText) element.dataset.levelLabel = '';
        element.style.visibility = 'hidden';
        const title = document.createTextNode(label.text);
        element.appendChild(title);
        element.title = label.text;
        if (label.note !== undefined) {
          const note = document.createElement('span');
          note.className = 'block font-normal text-warning';
          note.textContent = label.note;
          element.appendChild(note);
        }
        host.appendChild(element);
        return { label, element, title };
      });
    },
    update: (camera, width, height, shiftOf) => {
      const placed: { x: number; y: number; height: number }[] = [];
      for (const { label, element, title } of items) {
        point.set(label.x, label.y + shiftOf(label.floorKey), label.z).project(camera);
        // За камерой или далеко за краем кадра плашка не нужна.
        const hidden = point.z > 1 || Math.abs(point.x) > 1.5 || Math.abs(point.y) > 1.5;
        element.style.visibility = hidden ? 'hidden' : 'visible';
        if (hidden) continue;
        const x = (point.x * 0.5 + 0.5) * width;
        const y = (-point.y * 0.5 + 0.5) * height;
        if (label.compactText) {
          // При отдалении и взгляде сверху отметки могут проецироваться друг на друга.
          // Не измеряем DOM во время вращения: ширина плашки ограничена LABEL_CLASS.
          const compact = width < 520;
          const gap = (compact ? 20 : 24) + (label.note ? 16 : 0);
          if (
            placed.some(
              (p) => Math.abs(x - p.x) < 200 && Math.abs(y - p.y) < (y > p.y ? gap : p.height),
            )
          ) {
            element.style.visibility = 'hidden';
            continue;
          }
          placed.push({ x, y, height: gap });
          const text = compact ? label.compactText : label.text;
          if (title.data !== text) {
            title.data = text;
            element.classList.toggle('py-[var(--s-1)]', !compact);
            element.classList.toggle('py-0', compact);
          }
        }
        // Положение зависит от камеры - динамическое значение; центр плашки над точкой.
        element.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
      }
    },
    dispose: clear,
  };
};

import { OrthographicCamera } from 'three';
import { describe, expect, it } from 'vitest';

import { createGroupLabels } from './building-viewer-labels';

describe('подписи групп над зданием', () => {
  it('убирает наложение уровней и возвращает подписи, когда места снова хватает', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const labels = createGroupLabels(host);
    const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
    labels.set(
      ['Фундамент', 'Антресоль'].map((name, i) => ({
        key: name,
        floorKey: name,
        text: `${name} · ${i + 1}.1`,
        compactText: name,
        x: 0,
        y: i * 0.1,
        z: -1,
      })),
    );
    labels.update(camera, 320, 240, () => 0);
    expect(host.firstElementChild).toHaveTextContent(/^Фундамент$/);
    expect(host.lastElementChild).not.toBeVisible();
    labels.update(camera, 800, 640, () => 0);
    expect(host.lastElementChild).toBeVisible();
    expect(host.lastElementChild).toHaveTextContent('Антресоль · 2.1');
    labels.dispose();
    host.remove();
  });

  it('при сжатии подписи тома остаётся предупреждение об отдельных осях', () => {
    const host = document.createElement('div');
    const labels = createGroupLabels(host);
    const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 10);
    labels.set([
      {
        key: 'a',
        floorKey: 'a:0',
        text: 'Том 1',
        compactText: '1',
        note: 'Отдельно',
        x: 0,
        y: 0,
        z: -1,
      },
    ]);
    for (const width of [320, 1024]) {
      labels.update(camera, width, 480, () => 0);
      expect(host.querySelector('span')).toHaveTextContent('Отдельно');
    }
    labels.dispose();
  });

  it('у не поставленного на объект здания - вторая строка с пометкой и пунктирная рамка', () => {
    const host = document.createElement('div');
    const labels = createGroupLabels(host);
    labels.set([
      { key: 'p', text: 'Паркинг', x: 0, y: 0, z: 0, floorKey: 'p1:0:0' },
      {
        key: 'k6',
        text: 'Корп. 6',
        x: 0,
        y: 0,
        z: 0,
        floorKey: 'k6:0:0',
        note: 'не поставлен на объект',
      },
    ]);
    const [placed, lost] = [...host.children];
    expect(placed?.textContent).toBe('Паркинг');
    expect(placed?.className).not.toContain('border-dashed');
    expect(lost?.textContent).toBe('Корп. 6не поставлен на объект');
    expect(lost?.className).toContain('border-dashed');
    labels.dispose();
    expect(host.children).toHaveLength(0);
  });
});

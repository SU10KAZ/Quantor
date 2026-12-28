import { expect, test } from '@playwright/test';

import { mockVolumes, OLD_VOLUMES, PROJECT } from './volumes-mock';

/** «Объёмы»: таблица, происхождение числа, этажи, связь и загрузка ВОР. Сервер - синтетический. */

const PATH = `/projects/${PROJECT}/vor`;
const WIDTHS = [360, 390, 430, 768, 1280, 1440] as const;

/** Прокручивается не документ, а оболочка страницы: лишняя ширина ищется у всех, кто содержит main. */
const overflow = (): number => {
  let extra = 0;
  for (let node = document.querySelector('main'); node; node = node.parentElement) {
    extra = Math.max(extra, node.scrollWidth - node.clientWidth);
  }
  return extra;
};

test('ни один вид не прокручивается вбок', async ({ page }) => {
  await mockVolumes(page);
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    for (const [view, table] of [
      ['', 'Объёмы по конструкциям'],
      ['?view=floors', 'Объёмы по этажам'],
      ['?view=vor', 'Позиции ВОР'],
    ] as const) {
      await page.goto(`${PATH}${view}`);
      await expect(page.getByLabel(table).first()).toBeVisible();
      if (view === '') await page.getByRole('button', { name: 'Кладка, 200 мм' }).click();
      expect(await page.evaluate(overflow), `${width}${view}`).toBeLessThanOrEqual(0);
    }
  }
});

test('разница есть только у принятого целиком', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockVolumes(page);
  await page.goto(PATH);
  const row = (name: string) => page.getByRole('row').filter({ hasText: name });
  await expect(row('Кладка, 200 мм')).toContainText('ждёт приёмки');
  await expect(row('Кладка, 100 мм')).toContainText('+3,2');
  await expect(row('Монолитные стены')).toContainText('неполно');
  await expect(row('Кровля')).toContainText('нет данных: план кровли в проекте не обработан');
});

test('общая позиция ВОР названа, этажи - по корпусам с суммой листов', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockVolumes(page);
  await page.goto(PATH);
  const row = page.getByRole('row').filter({ hasText: 'Перегородки, 80 мм' }).first();
  await expect(row).toContainText('общая позиция с «Перегородки, 120 мм»');
  await expect(row).not.toContainText('140');
  await page.getByRole('button', { name: 'По этажам' }).click();
  await page.getByRole('button', { name: /^Корпус 2, 14 этаж/ }).click();
  const sum = page.getByRole('row').filter({ hasText: 'Перегородки, 80 мм' });
  await expect(sum).toContainText('100,0');
  await expect(sum).toContainText('2 листа');
});

test('этаж открывает «Откуда»: на широком экране рядом, на телефоне окном', async ({ page }) => {
  await mockVolumes(page);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(PATH);
    await page.getByRole('button', { name: 'Кладка, 200 мм' }).click();
    await expect(page.getByText('Ещё 2 этажа')).toBeVisible();
    await page.getByRole('button', { name: /15 этаж/ }).click();
    const panel = page.getByRole(width === 1440 ? 'complementary' : 'dialog', {
      name: /Откуда 28,7/,
    });
    await expect(panel).toContainText('АР1.1, лист 17');
    await expect(panel.getByRole('link', { name: 'Открыть на листе' })).toBeVisible();
  }
});

test('замена ВОР: предупреждение, загрузка, потерянные связи', async ({ page }) => {
  const writes = await mockVolumes(page);
  await page.goto(PATH);
  await page.getByRole('button', { name: 'Заменить ВОР' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toContainText('Связей с ним: 5');
  await dialog.getByText('ВОР редакция 2.xlsx').click();
  await dialog.getByRole('button', { name: 'Заменить' }).click();
  await expect(dialog).toContainText('Связей перенесено: 2, не перенесено: 1');
  expect(writes).toEqual([
    `POST /projects/${PROJECT}/cad/vor/from-revision`,
    `DELETE /projects/${PROJECT}/cad/vor/d1`,
  ]);
  await dialog.getByRole('button', { name: 'Связь с ВОР' }).click();
  await expect(page).toHaveURL(/view=vor/);
});

test('без права загрузки кнопок нет, причина написана', async ({ page }) => {
  await mockVolumes(page, { canUpload: false });
  await page.goto(PATH);
  await expect(page.getByText(/может сотрудник с правом загрузки/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Заменить ВОР' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Скачать Excel' })).toHaveCount(0);
});

test('старый итог: предложено пересчитать, принятое не выдумано', async ({ page }) => {
  await mockVolumes(page, { volumes: OLD_VOLUMES });
  await page.goto(PATH);
  await expect(page.getByText(/увидеть принятое отдельно/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Пересчитать' })).toBeVisible();
});

import { expect, test } from '@playwright/test';

test.beforeEach(async ({ context }) => {
  await context.addCookies([
    { name: 'quantor_session', value: 'admin', domain: '127.0.0.1', path: '/' },
  ]);
});

test('нет горизонтального скролла страницы', async ({ page }) => {
  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: 'Настройки' })).toBeVisible();

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow, 'таблица не должна растягивать страницу').toBeLessThanOrEqual(1);
});

test('разделы доступны через выдвижную панель', async ({ page }) => {
  await page.goto('/dashboard');

  const nav = page.getByRole('navigation', { name: 'Разделы управления' });
  await expect(nav).toBeHidden();

  await page.getByRole('button', { name: 'Разделы' }).click();
  await expect(nav).toBeVisible();
  await expect(nav.getByRole('link', { name: /Журнал/ })).toBeVisible();
});

test('меню закрывается по Escape и после перехода', async ({ page }) => {
  await page.goto('/dashboard');
  const open = page.getByRole('button', { name: 'Разделы' });
  await open.click();
  const dialog = page.getByRole('dialog', { name: 'Меню управления' });
  await expect(dialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(open).toBeFocused();
  await open.click();
  await dialog.getByRole('link', { name: /Пользователи и доступ/ }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('button', { name: 'Одобрить' })).toBeVisible();
});

test('на 360 px таблицы помещаются без боковой прокрутки', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  for (const path of ['users', 'jobs', 'workspaces', 'settings', 'feature-flags']) {
    await page.goto('/' + path);
    await expect(page.locator('.admin-table tbody tr').first()).toBeVisible();
    const overflow = await page
      .locator('main, .table-scroll, .admin-table tbody td')
      .evaluateAll((elements) =>
        elements
          .filter((el) => el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1)
          .map((el) => el.className),
      );
    expect(overflow, path).toEqual([]);
  }
});

test('в карточке заявителя можно открыть выбор роли', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await page.goto('/users');
  await page.getByRole('button', { name: 'Одобрить' }).click();
  const dialog = page.getByRole('dialog', { name: 'Одобрить заявку' });
  await expect(dialog.getByRole('combobox')).toBeVisible();
  expect(await dialog.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await dialog.getByRole('button', { name: 'Отмена' }).click();
  await expect(dialog).toBeHidden();
});

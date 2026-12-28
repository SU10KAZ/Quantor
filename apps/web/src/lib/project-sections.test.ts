import { describe, expect, it } from 'vitest';

import { ifcExportHref, projectMoreLinks, projectRoute, projectSections } from './project-sections';

/** Разделы проекта и меню «Ещё» по флагам: закрытое флагом не показывается. */

const SHEETS = '/projects/p1/workspace?page=2';
const keys = (features: Record<string, boolean>, sheetsHref: string | null = SHEETS) =>
  projectSections('p1', features, sheetsHref).map((section) => section.key);

describe('projectSections', () => {
  it('без флагов остаются «Обзор» и «Листы»', () => {
    expect(keys({})).toEqual(['summary', 'sheets']);
  });

  it('cad.export открывает «Здание», «Объёмы» и «Замечания»', () => {
    expect(keys({ 'cad.export': true })).toEqual([
      'summary',
      'sheets',
      'building',
      'volumes',
      'remarks',
    ]);
  });

  it('«Проверка IFC» - только при обоих флагах, адрес с режимом проверки', () => {
    expect(keys({ 'cad.ifc_export': true })).not.toContain('ifc');
    expect(keys({ 'cad.export': true })).not.toContain('ifc');
    const sections = projectSections('p1', { 'cad.export': true, 'cad.ifc_export': true }, SHEETS);
    expect(sections.find((section) => section.key === 'ifc')).toEqual({
      key: 'ifc',
      label: 'Проверка IFC',
      shortLabel: 'IFC',
      href: '/projects/p1/ifc?check=1',
    });
    expect(ifcExportHref('p1')).toBe('/projects/p1/ifc');
  });

  it('model.import раздела не добавляет: база для TENDER - в «Ещё»', () => {
    expect(keys({ 'model.import': true, 'cad.export': false })).toEqual(['summary', 'sheets']);
  });

  it('нет адреса листа - раздела «Листы» нет', () => {
    expect(keys({}, null)).toEqual(['summary']);
  });

  it('все разделы: подписи и адреса', () => {
    const sections = projectSections('p1', { 'cad.export': true, 'model.import': true }, SHEETS);
    expect(sections.map((section) => [section.label, section.href])).toEqual([
      ['Обзор', '/projects/p1'],
      ['Листы', SHEETS],
      ['Здание', '/projects/p1/building3d'],
      ['Объёмы', '/projects/p1/vor'],
      ['Замечания', '/projects/p1/remarks'],
    ]);
  });
});

const UNDERGROUND = ['Подземная гидроизоляция', '/projects/p1/underground'];
const FRAME = ['Этажи и корпуса', '/projects/p1/frame'];
const VERSIONS = ['Версии тендера', '/projects/p1/versions'];

describe('projectMoreLinks', () => {
  const links = (features: Record<string, boolean>, canReadCalcs = true) =>
    projectMoreLinks('p1', features, canReadCalcs).map((link) => [link.label, link.href]);

  it('без флагов меню пустое, cad.export даёт подземную гидроизоляцию', () => {
    expect(links({})).toEqual([]);
    expect(links({ 'cad.export': true, 'project.consistency': false })).toEqual([UNDERGROUND]);
  });

  it('каждый пункт открывается своим флагом', () => {
    expect(links({ 'project.consistency': true })).toEqual([
      FRAME,
      ['Сведения о листах', '/projects/p1/sheets'],
      ['Вопросы к документации', '/projects/p1/doc-questions'],
    ]);
    expect(links({ 'tender.versions': true })).toEqual([VERSIONS]);
    expect(links({ 'model.import': true })).toEqual([['База для TENDER', '/projects/p1/model']]);
    expect(links({ 'tender.exchange': true })).toEqual([['Расчёты TENDER', '/projects/p1/calcs']]);
  });

  it('без права на расчёты пункт ведёт на вкладку токенов, как ссылка на обзоре', () => {
    expect(links({ 'tender.exchange': true }, false)).toEqual([
      ['Расчёты TENDER', '/projects/p1/calcs?tab=tokens'],
    ]);
  });
});

describe('projectRoute', () => {
  it.each([
    ['/projects/p1', 'summary'],
    ['/projects/p1/', 'summary'],
    ['/projects/p1/workspace', 'sheets'],
    ['/projects/p1/building3d', 'building'],
    ['/projects/p1/ifc', 'ifc'],
    ['/projects/p1/vor', 'volumes'],
    ['/projects/p1/remarks', 'remarks'],
    ['/projects/p1/sheets', null],
    ['/projects/p1/model', null],
  ])('%s - раздел %s', (pathname, section) => {
    expect(projectRoute(pathname)).toEqual({ projectId: 'p1', section });
  });

  it.each([null, '/', '/projects', '/projects/new', '/settings', '/queue'])(
    '%s - вне проекта',
    (pathname) => {
      expect(projectRoute(pathname)).toBeNull();
    },
  );
});

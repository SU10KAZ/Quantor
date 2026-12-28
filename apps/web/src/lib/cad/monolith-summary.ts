import type { CadMonolithSheetRead } from '@quantor/api-client';

import { countOf } from '@/lib/format';

/** Сводка контуров КР листа словами: вид схемы, способ построения, состав элементов. */

export const monolithKindLabel = (kind: string): string => {
  switch (kind) {
    case 'vertical':
      return 'Стены и колонны';
    case 'horizontal':
      return 'Перекрытия';
    case 'foundation':
      return 'Фундамент';
    case 'combined':
      return 'Смешанный';
    case 'unknown':
      return 'Не определён';
    default:
      return kind;
  }
};

export const monolithModeLabel = (mode: string): string => {
  if (mode === 'revit_raster_tiles') return 'растр-тайлы';
  if (mode === 'single_raster') return 'единый растр';
  if (mode === 'mixed') return 'растр и вектор';
  return 'вектор';
};

const coreWord = (count: number): string => {
  const tail = count % 100;
  const last = count % 10;
  if (tail >= 11 && tail <= 14) return 'ядер';
  if (last === 1) return 'ядро';
  if (last >= 2 && last <= 4) return 'ядра';
  return 'ядер';
};

const formatCompactArea = (area: number): string => {
  if (area >= 100) return Math.round(area).toString();
  if (area >= 10) return area.toFixed(1);
  return area.toFixed(2);
};

/**
 * Компактная сводка элементов монолита для одной строки листа:
 * например, `плита 1862 м² · 22 кол · 2 ядра`.
 */
export const monolithCompactSummary = (sheet: CadMonolithSheetRead): string => {
  const keys = Array.from(new Set([...Object.keys(sheet.areas_m2), ...Object.keys(sheet.counts)]));
  const parts: string[] = [];

  for (const key of keys) {
    const count = sheet.counts[key];
    const area = sheet.areas_m2[key];
    const hasCount = count !== undefined && count > 0;
    const hasArea = area !== undefined && area > 0;
    if (!hasCount && !hasArea) continue;

    switch (key) {
      case 'slab':
        if (hasArea) parts.push(`плита ${formatCompactArea(area)} м²`);
        else if (hasCount) parts.push(countOf(count, ['плита', 'плиты', 'плит']));
        break;
      case 'foundation':
        if (hasArea) parts.push(`фундамент ${formatCompactArea(area)} м²`);
        else if (hasCount) parts.push(`${count} фунд.`);
        break;
      case 'slab_hole':
        if (hasCount) parts.push(`${count} проём.`);
        else if (hasArea) parts.push(`проёмы ${formatCompactArea(area)} м²`);
        break;
      case 'column':
        if (hasCount) parts.push(`${count} кол`);
        else if (hasArea) parts.push(`колонны ${formatCompactArea(area)} м²`);
        break;
      case 'pillar':
        if (hasCount) parts.push(`${count} пил`);
        else if (hasArea) parts.push(`пилоны ${formatCompactArea(area)} м²`);
        break;
      case 'wall':
        if (hasCount) parts.push(`${count} стен`);
        else if (hasArea) parts.push(`стены ${formatCompactArea(area)} м²`);
        break;
      case 'core':
        if (hasCount) parts.push(`${count} ${coreWord(count)}`);
        else if (hasArea) parts.push(`ядра ${formatCompactArea(area)} м²`);
        break;
      default: {
        const label = ELEMENT_CLASS_LABELS[key] ?? key;
        if (hasCount && hasArea) {
          parts.push(`${label}: ${count} (${formatCompactArea(area)} м²)`);
        } else if (hasCount) {
          parts.push(`${label}: ${count}`);
        } else if (hasArea) {
          parts.push(`${label} ${formatCompactArea(area)} м²`);
        }
        break;
      }
    }
  }

  return parts.join(' · ');
};

const ELEMENT_CLASS_LABELS: Readonly<Record<string, string>> = {
  slab: 'Плиты',
  foundation: 'Фундамент',
  slab_hole: 'Проёмы',
  side_slab: 'Соседние части плит',
  shaft_review: 'Возможные проёмы',
  stair_review: 'Лестницы на проверку',
  column: 'Колонны',
  pillar: 'Пилоны',
  wall: 'Стены',
  core: 'Ядра',
  vertical: 'Стены и колонны',
  beam: 'Балки',
  capital: 'Капители',
  zone: 'Зоны толщины',
  unresolved_zone: 'Зоны без толщины',
  review: 'Спорные',
  frame: 'Рамки без подтверждения',
  core_candidate: 'Стены у проёмов',
};

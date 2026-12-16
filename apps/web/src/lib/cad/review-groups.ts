export const priorities = [
  'Масштаб и корпус',
  'Полнота уровней',
  'Высота и толщина',
  'Проёмы и опоры',
  'Кромки и фрагменты',
  'Другие замечания',
  'Выборочная сверка',
] as const;

export type ReviewPriority = 0 | 1 | 2 | 3 | 4 | 5 | 6;

interface Finding<T> {
  item: T;
  priority: ReviewPriority;
  cause: string;
  context: readonly unknown[];
  variant: string;
}

// Совпадение — подсказка для навигации, не основание переносить решение.
export function reviewGroups<T>(findings: Finding<T>[]) {
  const buckets = new Map<string, Finding<T>[]>();
  for (const finding of findings) {
    const key = JSON.stringify([finding.priority, finding.cause, finding.context]);
    const bucket = buckets.get(key);
    if (bucket) bucket.push(finding);
    else buckets.set(key, [finding]);
  }
  return Array.from(buckets.values(), (members) => {
    const counts = new Map<string, number>();
    for (const { variant } of members) counts.set(variant, (counts.get(variant) ?? 0) + 1);
    // При равенстве сохраняем первый экземпляр в порядке источника.
    const sample = members.reduce((best, next) =>
      counts.get(next.variant)! > counts.get(best.variant)! ? next : best,
    );
    const typical = members.filter((m) => m.variant === sample.variant);
    const exceptions = members.filter((m) => m.variant !== sample.variant);
    return { sample, typical, exceptions };
  }).sort((a, b) => a.sample.priority - b.sample.priority);
}

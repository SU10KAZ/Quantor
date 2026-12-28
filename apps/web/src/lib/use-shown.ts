'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** Сообщает один раз, когда блок показался на экране или почти до него докрутили. */
export const useShown = <T extends Element>(onShown: () => void): RefObject<T | null> => {
  const ref = useRef<T>(null);
  const report = useRef(onShown);
  useEffect(() => {
    report.current = onShown;
  });

  useEffect(() => {
    const node = ref.current;
    if (node === null) return;
    // Без наблюдателя (старый браузер, тесты) блок считается показанным: данные важнее экономии.
    if (typeof IntersectionObserver === 'undefined') {
      report.current();
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        observer.disconnect();
        report.current();
      },
      { rootMargin: '120px' },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return ref;
};

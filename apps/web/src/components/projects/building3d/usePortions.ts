'use client';

import { useEffect, useRef, useState } from 'react';

/**
 * Значение, которое меняется часто, - порциями: пока идёт загрузка (`loading`), новое значение отдаётся не
 * чаще раза в `intervalMs`; загрузка кончилась - сразу. Нужно 3D здания: сотни видов приходят по одному, а
 * каждая порция перестраивает сцену.
 */
export const usePortions = <T>(value: T, loading: boolean, intervalMs = 1000): T => {
  const [shown, setShown] = useState(value);
  const latest = useRef(value);
  useEffect(() => {
    latest.current = value;
  }, [value]);
  useEffect(() => {
    if (!loading) return undefined;
    const timer = setInterval(() => setShown(latest.current), intervalMs);
    return () => clearInterval(timer);
  }, [loading, intervalMs]);
  return loading ? shown : value;
};

'use client';

import { useEffect, useRef, type RefObject } from 'react';

/** Компонент ещё на экране: проверка после долгого ожидания, прежде чем что-то менять. */
export const useMounted = (): RefObject<boolean> => {
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return mounted;
};

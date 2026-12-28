'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';

import type { ISize } from './house-layout';

/** Размер блока в пикселях; `null`, пока он не измерен. */
export const useElementSize = <T extends HTMLElement>(): readonly [
  RefObject<T | null>,
  ISize | null,
] => {
  const ref = useRef<T>(null);
  const [size, setSize] = useState<ISize | null>(null);

  useEffect(() => {
    const node = ref.current;
    if (node === null) return;
    const measure = (): void => {
      const { clientWidth: width, clientHeight: height } = node;
      setSize((before) =>
        before?.width === width && before.height === height ? before : { width, height },
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return [ref, size];
};

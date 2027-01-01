'use client';
import { useEffect, useRef } from 'react';

// После асинхронной загрузки списка браузер уже мог пропустить переход к якорю.
export function useReturnRow(ready: boolean) {
  const restored = useRef(false);
  useEffect(() => {
    if (!ready || restored.current) return;
    const id = window.location.hash.slice(1);
    if (!id.startsWith('sheet-')) return;
    const row = document.getElementById(id);
    if (!row) return;
    restored.current = true;
    row.scrollIntoView?.({ block: 'nearest' });
    row.querySelector<HTMLElement>('button:not(:disabled)')?.focus({ preventScroll: true });
  }, [ready]);
}

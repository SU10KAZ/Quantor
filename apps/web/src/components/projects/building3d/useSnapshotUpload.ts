'use client';

import { writeCadBuildingSnapshot } from '@quantor/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, type RefObject } from 'react';

import type { IBuildingViewer } from '@/lib/cad/building-viewer-scene';
import { buildingSnapshotKey, fetchBuildingSnapshot } from '@/lib/overview/snapshot-queries';
import { useHasPermission } from '@/lib/session';

import { useBuildingChrome } from './shell/building-chrome';

/** Предел сервера. */
const MAX_BYTES = 1024 * 1024;
/** Сначала человек получает модель, потом портал - картинку. */
const DELAY_MS = 1_500;
const IDLE_WAIT_MS = 3_000;

/** Модель ещё движется или потерян WebGL: снимок просят снова, но не бесконечно. */
const TRIES = 3;

const storageKey = (projectId: string) => `quantor.building-snapshot.kr-v1.${projectId}`;

/** Хранилище бывает закрыто настройками браузера: тогда снимок просто отправится ещё раз. */
const sentImage = (projectId: string): string | null => {
  try {
    return window.localStorage.getItem(storageKey(projectId));
  } catch {
    return null;
  }
};

/** FNV-1a по байтам картинки: `crypto.subtle` на адресе без HTTPS недоступен. */
const digestOf = async (image: Blob): Promise<string> => {
  let hash = 0x811c9dc5;
  for (const byte of new Uint8Array(await image.arrayBuffer())) {
    hash = Math.imul(hash ^ byte, 0x01000193) >>> 0;
  }
  return `${image.size}:${hash.toString(16)}`;
};

const whenIdle = (run: () => void): (() => void) => {
  let idle: number | null = null;
  const timer = window.setTimeout(() => {
    // Safari до 26 версии requestIdleCallback не знает.
    if (typeof window.requestIdleCallback !== 'function') run();
    else idle = window.requestIdleCallback(run, { timeout: IDLE_WAIT_MS });
  }, DELAY_MS);
  return () => {
    window.clearTimeout(timer);
    if (idle !== null) window.cancelIdleCallback(idle);
  };
};

/** Что сейчас стоит на экране в исходном виде. */
export interface ISnapshotView {
  /** Меняется вместе с моделью: по нему снимок делается заново. */
  readonly version: string;
  /** Часть модели не пришла: такой снимок готовый не заменяет. */
  readonly partial?: boolean;
}

/**
 * Отправляет снимок модели для главной (ADR-0077). `view` - `null`, пока модель грузится или показана не
 * в исходном виде. Сравнивается сама картинка: та же, что уже отправлена, второй раз не уходит.
 */
export const useSnapshotUpload = (
  viewer: RefObject<IBuildingViewer | null>,
  view: ISnapshotView | null,
): void => {
  const { snapshotOf: projectId, snapshotSpare: spare = false } = useBuildingChrome();
  const allowed = useHasPermission('document.upload');
  const client = useQueryClient();
  const version = view?.version ?? null;
  const partial = spare || view?.partial === true;
  /** Разобранный вид: сняли выбор или фильтр - модель та же, рисовать её заново незачем. */
  const done = useRef<string | null>(null);

  useEffect(() => {
    if (projectId === null || version === null || !allowed) return undefined;
    const shown = `${projectId} ${version} ${partial}`;
    if (done.current === shown) return undefined;
    let stopped = false;
    let cancel = (): void => undefined;
    const send = async (left: number): Promise<void> => {
      try {
        const image = (await viewer.current?.snapshot()) ?? null;
        if (stopped) return;
        if (image === null) {
          if (left > 1) cancel = whenIdle(() => void send(left - 1));
          return;
        }
        done.current = shown;
        if (image.size > MAX_BYTES) return;
        const digest = await digestOf(image);
        if (sentImage(projectId) === digest) return;
        if (partial && (await fetchBuildingSnapshot(projectId)) !== null) return;
        await writeCadBuildingSnapshot({
          throwOnError: true,
          path: { project_id: projectId },
          body: image,
          headers: { 'X-Quantor-Snapshot': 'kr-v1', 'Content-Type': image.type },
        });
        await client.invalidateQueries({ queryKey: buildingSnapshotKey(projectId) });
        window.localStorage.setItem(storageKey(projectId), digest);
      } catch {
        // Снимок - украшение главной: человеку об отказе сообщать нечего.
      }
    };
    cancel = whenIdle(() => void send(TRIES));
    return () => {
      stopped = true;
      cancel();
    };
  }, [allowed, client, partial, projectId, version, viewer]);
};

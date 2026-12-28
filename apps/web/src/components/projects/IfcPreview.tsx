'use client';

import { downloadCadModelIfc, downloadCadMaskIfc } from '@quantor/api-client';
import { useEffect, useRef, useState } from 'react';

import { Button, Dialog } from '@/components/ui';
import { cadErrorText } from '@/lib/cad/errors';
import { unwrap } from '@/lib/queries';

interface IIfcPreviewProps {
  model?: { projectId: string; jobId: string; preliminary?: boolean };
}

/** Локальный IFC не уходит на сервер. Готовая выгрузка читается по тому же маршруту, что и скачивание. */
export const IfcPreview = ({ model }: IIfcPreviewProps) => {
  const [open, setOpen] = useState(false);
  const [viewer, setViewer] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const blob = useRef<Blob | null>(null);
  const request = useRef<AbortController | null>(null);

  const close = () => {
    request.current?.abort();
    request.current = null;
    blob.current = null;
    setViewer(null);
    setOpen(false);
    setBusy(false);
    setFailure(null);
  };

  useEffect(() => {
    if (!open) return;
    const listener = (event: MessageEvent) => {
      if (
        frame.current &&
        event.origin === window.location.origin &&
        event.source === frame.current.contentWindow &&
        event.data === 'quantor:close'
      )
        close();
    };
    window.addEventListener('message', listener);
    return () => {
      window.removeEventListener('message', listener);
      request.current?.abort();
    };
  }, [open]);

  const launch = async () => {
    setOpen(true);
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      // Портал запрещает встраивание страниц. Загружаем автономный модуль только с нашего статического пути.
      const response = await fetch('/ifc.html', {
        mode: 'same-origin',
        redirect: 'error',
        signal: controller.signal,
      });
      if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'text/html')
        throw new Error();
      const html = await response.text();
      if (!html.includes('<title>Quantor IFC</title>')) throw new Error();
      if (controller.signal.aborted) return;
      setViewer(html);
    } catch {
      if (!controller.signal.aborted) {
        setFailure('Не удалось загрузить просмотрщик. Обновите страницу и повторите попытку.');
        setBusy(false);
      }
      return;
    }
    try {
      if (!model) return;
      const file = unwrap(
        await (model.preliminary ? downloadCadMaskIfc : downloadCadModelIfc)({
          throwOnError: true,
          parseAs: 'blob',
          signal: controller.signal,
          path: { project_id: model.projectId, job_id: model.jobId },
        }),
      );
      if (!controller.signal.aborted) blob.current = file;
    } catch (error) {
      if (!controller.signal.aborted) setFailure(cadErrorText(error));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  return (
    <>
      <Button className="min-h-[36px] justify-center" onClick={() => void launch()}>
        {model ? 'Посмотреть IFC' : 'Открыть IFC'}
      </Button>
      <Dialog
        open={open}
        title={model?.preliminary ? 'IFC · Предварительно, не принято' : 'Просмотр IFC'}
        size="xl"
        bodyClassName="q-viewer"
        onClose={close}
      >
        <button
          type="button"
          className="q-viewer-close"
          aria-label="Закрыть просмотр"
          onClick={close}
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
          >
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
        {busy && <p role="status">Открываем IFC…</p>}
        {failure && <p role="alert">{failure}</p>}
        {open && !busy && !failure && viewer && (
          <iframe
            title="Модель IFC"
            className="h-[75dvh] w-full flex-none rounded-[var(--radius-md)] border border-border"
            ref={frame}
            srcDoc={viewer}
            onLoad={() => {
              if (blob.current)
                frame.current?.contentWindow?.postMessage(
                  { type: 'quantor:model', blob: blob.current },
                  window.location.origin,
                );
            }}
          />
        )}
      </Dialog>
    </>
  );
};

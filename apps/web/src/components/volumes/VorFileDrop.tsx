'use client';

import { useRef, useState, type DragEvent, type FC } from 'react';

import { Button, cx } from '@/components/ui';
import { formatBytes } from '@/lib/format';
import { isVorBook, MAX_VOR_BYTES } from '@/lib/vor-fill/load-vor';

interface IVorFileDropProps {
  readonly file: File | null;
  readonly disabled: boolean;
  readonly onFile: (file: File | null) => void;
}

const refusalOf = (file: File): string | null => {
  if (!isVorBook(file.name)) return 'нужна книга Excel .xlsx';
  return file.size > MAX_VOR_BYTES ? `книга больше ${formatBytes(MAX_VOR_BYTES)}` : null;
};

/** Книга ВОР с диска: перетащить или выбрать. Книга одна, другой формат не принимается. */
export const VorFileDrop: FC<IVorFileDropProps> = ({ file, disabled, onFile }) => {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  const take = (files: FileList | null): void => {
    const [picked] = Array.from(files ?? []);
    if (picked === undefined) return;
    const reason = refusalOf(picked);
    setRefusal(reason === null ? null : `«${picked.name}» не подходит: ${reason}`);
    onFile(reason === null ? picked : null);
  };

  const drop = (event: DragEvent<HTMLDivElement>): void => {
    event.preventDefault();
    setDragging(false);
    if (!disabled) take(event.dataTransfer.files);
  };

  return (
    <div className="flex flex-col gap-[var(--s-3)]">
      <div
        data-testid="vor-drop"
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
        className={cx(
          'flex flex-col items-center gap-[var(--s-4)] rounded-[var(--radius-md)] border border-dashed px-[var(--s-6)] py-[var(--s-7)] text-center transition-colors duration-[var(--dur-fast)]',
          dragging ? 'border-accent bg-accent-soft' : 'border-border-strong',
          disabled && 'opacity-50',
        )}
      >
        {file === null ? (
          <p className="m-0 text-sm text-muted">Перетащите сюда книгу Excel .xlsx</p>
        ) : (
          <p className="m-0 text-sm [overflow-wrap:anywhere]">
            {file.name} <span className="text-muted">· {formatBytes(file.size)}</span>
          </p>
        )}
        <Button
          disabled={disabled}
          onClick={() => input.current?.click()}
          className="max-md:min-h-[44px]"
        >
          {file === null ? 'Выбрать файл' : 'Выбрать другой'}
        </Button>
        <input
          ref={input}
          type="file"
          accept=".xlsx"
          aria-label="Книга ВОР"
          tabIndex={-1}
          className="visually-hidden"
          disabled={disabled}
          onChange={(event) => {
            take(event.target.files);
            // Без сброса повторный выбор того же файла не вызовет событие.
            event.target.value = '';
          }}
        />
      </div>
      {refusal !== null && (
        <p role="alert" className="m-0 text-sm text-danger [overflow-wrap:anywhere]">
          {refusal}
        </p>
      )}
    </div>
  );
};

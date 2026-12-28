import { SheetPagePreview } from '@/components/consistency/SheetPagePreview';

interface IReviewPage {
  readonly label: string;
  readonly revision?: string;
  readonly page: number;
}

interface IReviewSheetProps {
  readonly pages: IReviewPage[];
  readonly revision: string;
  readonly index: number;
  readonly onChange: (index: number) => void;
  readonly onOpen: (page: number, revision?: string) => void;
}

export function SiteReviewSheet({ pages, revision, index, onChange, onOpen }: IReviewSheetProps) {
  const active = pages[index] ?? pages[0];
  const documentId = active?.revision ?? revision;
  if (!active || !documentId)
    return <p className="text-muted">Лист не привязан. Уточните том и ревизию по штампу.</p>;
  const title = active.label + ' · стр. ' + active.page;
  return (
    <section aria-label="Исходный лист" className="grid min-w-0 gap-2">
      <div className="flex flex-wrap gap-2">
        {pages.map((item, i) => (
          <button
            type="button"
            className="min-h-11 cursor-pointer rounded-md border border-border px-3 text-accent aria-pressed:bg-surface-muted"
            aria-pressed={i === index}
            key={JSON.stringify([item.page, item.label, item.revision])}
            onClick={() => onChange(i)}
          >
            {item.label} · стр. {item.page}
          </button>
        ))}
      </div>
      <div className="h-[clamp(280px,44dvh,580px)] min-w-0 overflow-hidden [&_iframe]:h-full [&_iframe]:min-h-0 [&_iframe]:flex-1 [&>div]:h-full">
        <SheetPagePreview
          key={JSON.stringify([documentId, active.page])}
          revisionId={documentId}
          pageIndex={active.page - 1}
          label={title}
        />
      </div>
      <button
        type="button"
        className="min-h-11 cursor-pointer text-left text-accent hover:underline"
        onClick={() =>
          active.revision ? onOpen(active.page, active.revision) : onOpen(active.page)
        }
      >
        Открыть в просмотрщике · стр. {active.page}
      </button>
    </section>
  );
}

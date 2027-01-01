'use client';

import { useState } from 'react';
import { Button } from '@/components/ui';
import type { ReviewRow } from '@/lib/cad/ifc-review-queue';

interface Props {
  lead: ReviewRow;
  others?: readonly ReviewRow[];
  busy?: boolean;
  onOpen: (row: ReviewRow) => void;
}

/** Похожие причины не означают совпадения контуров. Открываем каждый исходный лист отдельно. */
export function ReviewGroup({ lead, others, busy, onOpen }: Props) {
  const [expanded, setExpanded] = useState(false);
  if (!others?.length) return null;
  const buildings = lead.sheet.building_keys;
  return (
    <details
      className="mt-2 min-w-0 basis-full text-sm"
      onToggle={(e) => setExpanded(e.currentTarget.open)}
    >
      <summary className="min-h-11 cursor-pointer py-3 text-accent">
        Ещё листов с такими признаками · {others.length} ·{' '}
        {buildings.length ? 'Корпус ' + buildings.join(', ') : 'Корпус не определён'}
      </summary>
      {expanded && (
        <div className="grid max-h-72 gap-1 overflow-y-auto rounded-lg bg-surface-muted p-2">
          {others.map((row) => (
            <div key={row.sheet.id} className="flex flex-wrap items-center gap-2">
              <Button
                variant="ghost"
                className="min-h-11"
                disabled={busy}
                onClick={() => onOpen(row)}
              >
                Открыть лист {row.sheet.page_index}
              </Button>
              <span className="min-w-0 flex-[1_1_160px] text-xs [overflow-wrap:anywhere]">
                {row.sheet.title || 'План'}
                {row.sheet.qa_notes[0] && ' · ' + row.sheet.qa_notes[0]}
              </span>
            </div>
          ))}
        </div>
      )}
    </details>
  );
}

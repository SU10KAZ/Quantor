import { Button } from '@/components/ui';

import type { FrameTrialControls } from './useFrameTrial';

function holdMessage(reason: string) {
  switch (reason) {
    case 'material':
      return 'Риск потери материала: заливка не подтверждает границу выреза.';
    case 'ambiguous_frame':
    case 'competing_side':
    case 'ambiguous':
      return 'В рамке несколько возможных границ.';
    case 'stale':
      return 'Замечание относится к прежней версии листа или уже закрыто.';
    case 'duplicate_frame':
      return 'На листе есть совпадающие рамки.';
    case 'duplicate_mask':
      return 'Не удалось однозначно определить исходный контур.';
    case 'view':
      return 'Не удалось привязать рамку к одному виду.';
    case 'visibility':
      return 'Границу не удалось подтвердить по видимой части PDF.';
    case 'stairs_unverified':
      return 'Не удалось проверить зоны лестниц.';
    case 'tile':
    case 'ambiguous_tile':
    case 'tile_border':
    case 'seam_gap':
      return 'Проверьте границу на стыке растровых вставок.';
    case 'short':
    case 'broken_side':
    case 'broken_corner':
    case 'line':
      return 'На PDF недостаточно чётко видна непрерывная граница.';
    case 'unchanged':
      return 'Новая граница совпадает с опубликованной.';
    case 'scope':
    case 'outside':
      return 'Изменение выходит за пределы рамки.';
    case 'boundary':
    case 'ring':
    case 'topology':
      return 'Проверьте пересечения контуров и положение вырезов.';
    case 'fill':
      return 'Граница не подтверждена заливкой.';
    case 'stairs':
    case 'stair':
      return 'Рамка затрагивает зону лестницы.';
    case 'edges':
    case 'edge_ids':
      return 'Замечание привязано к отдельным рёбрам.';
    case 'excluded':
      return 'Рамка попала в исключённую область.';
    case 'unsupported':
      return 'Для этого вида контуры построить нельзя.';
    default:
      return `Проверьте границы по PDF. Код причины: ${reason}.`;
  }
}

export function FrameReview({
  comparison: c,
  number,
}: {
  comparison: FrameTrialControls;
  number: number;
}) {
  const comparing = !c.message && !c.pending;
  const risks = new Set([...(c.serverRisks ?? []), ...(c.risks ?? [])]);
  return (
    <div
      role="group"
      aria-label="Сравнение в рамке"
      className="grid min-w-0 gap-2 border-t border-border pt-2 text-xs"
    >
      <strong>Замечание №{number} · сравнение в рамке</strong>
      <div aria-live="polite" className="grid gap-1">
        {c.serverMessage && <p>{c.serverMessage}</p>}
        {c.hold && (
          <p className="text-warning [overflow-wrap:anywhere]">
            Сервер не предложил вариант. {holdMessage(c.hold)}
          </p>
        )}
        {c.pending ? (
          <p>Читаем варианты…</p>
        ) : c.stopped ? (
          <p>Сравнение завершено. Показаны слои листа.</p>
        ) : c.message && (c.local || (!c.serverMessage && !c.hold)) ? (
          <p>
            {c.local && 'Локальный файл: '}
            {c.message}
          </p>
        ) : null}
      </div>
      {c.launch && (
        <Button compact className="whitespace-normal" onClick={c.launch}>
          Построить контуры по замечаниям
        </Button>
      )}
      {c.refresh && (
        <Button compact onClick={c.refresh}>
          Обновить результат
        </Button>
      )}
      {risks.size > 0 && (
        <div role="note" className="grid gap-1 rounded border border-warning p-2 text-warning">
          {!!c.serverRisks?.length && (
            <strong>
              {c.local && c.risks?.some((risk) => !c.serverRisks?.includes(risk))
                ? 'Предупреждения сервера и файла'
                : 'Предупреждения сервера для этой рамки'}
            </strong>
          )}
          {risks.has('material') && (
            <p>
              Риск потери материала. По данным файла заливка не подтверждает границу. Вариант
              показан для разбора ошибки.
            </p>
          )}
          {risks.has('ink') && <p>Вырез захватывает тёмный штрих. Проверьте назначение линии.</p>}
          {risks.has('seam') && <p>Проверьте стык растровых вставок.</p>}
        </div>
      )}
      {comparing && (
        <>
          <strong>{c.local ? 'Локальный файл' : 'Вариант сервера'}</strong>
          <div className="flex flex-wrap gap-1">
            {(
              [
                ['before', 'До'],
                ['after', 'После'],
                ['overlay', 'Наложение'],
              ] as const
            ).map(([key, title]) => (
              <Button
                key={key}
                compact
                aria-pressed={c.mode === key}
                variant={c.mode === key ? 'primary' : undefined}
                onClick={() => c.show(key)}
              >
                {title}
              </Button>
            ))}
          </div>
          {c.hole && (
            <p>
              Вырез плиты. Проверьте четыре стороны и углы по PDF. Прямоугольная граница сама по
              себе не подтверждает наличие проёма.
            </p>
          )}
          <p>
            Показан один контур. Синий — опубликованный, оранжевый — вариант. В наложении разница
            выделена жёлтым.
          </p>
        </>
      )}
      {(comparing || c.local) && (
        <Button compact onClick={() => c.open(null)}>
          {comparing ? 'Завершить сравнение' : 'Закрыть локальный файл'}
        </Button>
      )}
      {c.resume && (
        <Button compact onClick={c.resume}>
          Показать вариант сервера
        </Button>
      )}
      <label className="cursor-pointer rounded border border-border px-2 py-1 text-center hover:bg-surface-muted focus-within:ring-2 focus-within:ring-accent">
        Открыть варианты с компьютера
        <input
          type="file"
          accept=".json,application/json"
          className="sr-only"
          onChange={(event) => {
            const input = event.currentTarget;
            const file = input.files?.[0];
            input.value = '';
            if (file) c.open(file);
          }}
        />
      </label>
      <p className="text-muted">
        Файл остаётся в браузере. Сравнение не меняет контур и статус замечания.
      </p>
    </div>
  );
}

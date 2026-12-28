import type { ISheetMenuItem } from './SheetMenu';

interface IMenuInput {
  readonly phone: boolean;
  /** Окно обработки; `null` - расчёт листов закрыт. */
  readonly processing: { readonly note: string | null; readonly onOpen: () => void } | null;
  readonly onDetails: () => void;
  readonly recognition: {
    readonly on: boolean;
    /** «12 блоков на листе»; `null` - ещё не прочитано. */
    readonly note: string | null;
    readonly onToggle: () => void;
  };
  /** Файлы и DXF листа; `null` - расчёт листов закрыт. */
  readonly onFiles: (() => void) | null;
  /** Телефон: то, что на широком экране стоит в строке листа и в полосе. */
  readonly remark: { readonly label: string; readonly onClick: () => void } | null;
  readonly measuring: { readonly label: string; readonly onStart: () => void } | null;
  readonly beside: { readonly on: boolean; readonly onToggle: () => void } | null;
  readonly onFit: () => void;
  readonly onFitWidth: () => void;
  readonly pan: { readonly on: boolean; readonly onToggle: () => void } | null;
}

/** Пункты меню листа и его раздела «Вид чертежа». */
export const sheetMenuItems = ({
  phone,
  processing,
  onDetails,
  recognition,
  onFiles,
  remark,
  measuring,
  beside,
  onFit,
  onFitWidth,
  pan,
}: IMenuInput): {
  readonly items: readonly ISheetMenuItem[];
  readonly view: readonly ISheetMenuItem[];
} => ({
  items: [
    ...(phone && remark ? [remark] : []),
    ...(processing
      ? [{ label: 'Обработка листа', note: processing.note, onClick: processing.onOpen }]
      : []),
    { label: 'Подробности листа', onClick: onDetails },
    ...(onFiles ? [{ label: 'Файлы и DXF', onClick: onFiles }] : []),
    ...(phone && measuring ? [{ label: measuring.label, onClick: measuring.onStart }] : []),
    {
      label: 'Распознавание',
      note: recognition.note,
      on: recognition.on,
      onClick: recognition.onToggle,
    },
  ],
  view: [
    ...(phone && beside
      ? [{ label: 'План и 3D рядом', on: beside.on, onClick: beside.onToggle }]
      : []),
    ...(phone ? [{ label: 'Весь лист', onClick: onFit }] : []),
    { label: 'По ширине', onClick: onFitWidth },
    ...(pan ? [{ label: 'Панорама', on: pan.on, onClick: pan.onToggle }] : []),
  ],
});

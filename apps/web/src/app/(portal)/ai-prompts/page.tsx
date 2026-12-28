'use client';

import { AiPromptsBoard } from '@/components/ai-prompts/AiPromptsBoard';
import { TopBar } from '@/components/shell/TopBar';

/** Промпты ИИ-проверки: версии, правка, активация и статистика (системный администратор). */
const AiPromptsPage = () => (
  <>
    <TopBar title="Промпты ИИ" back={{ label: 'Настройки', href: '/settings' }} />
    <main className="min-w-0 flex-1 px-[var(--s-5)] py-[var(--s-6)] md:px-[var(--s-7)] md:py-[var(--s-7)]">
      <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-[var(--s-6)]">
        <AiPromptsBoard />
      </div>
    </main>
  </>
);

export default AiPromptsPage;

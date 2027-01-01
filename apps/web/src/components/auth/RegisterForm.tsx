'use client';

import { register } from '@quantor/api-client';
import Link from 'next/link';
import { accessHref } from './AccessPanel';
import styles from './access.module.css';
import { useState, type FormEvent } from 'react';

import { SubmitArrow } from './SubmitArrow';
import { TextField } from '@/components/auth/TextField';
import { Button, ErrorState } from '@/components/ui';
import { errorMessage, extractCode, extractMessage } from '@/lib/errors';

/**
 * Заявка на доступ.
 *
 * Регистрация не даёт доступа сама по себе: заявку одобряет администратор и сразу
 * назначает пространство и роль. Поэтому после отправки — не вход, а объяснение, что
 * будет дальше. Ответ сервера одинаков для нового и занятого адреса, и экран тоже.
 */

const MIN_PASSWORD_LENGTH = 10;

export const RegisterForm = ({ next }: { next: string }) => {
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [pending, setPending] = useState(false);
  const [sent, setSent] = useState(false);
  const [failure, setFailure] = useState<{ code: string; text: string } | null>(null);

  const mismatch = repeat.length > 0 && repeat !== password;
  const canSubmit =
    email.trim().length > 0 &&
    name.trim().length > 0 &&
    password.length >= MIN_PASSWORD_LENGTH &&
    repeat === password &&
    !pending;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    setFailure(null);
    setPending(true);

    try {
      await register({
        throwOnError: true,
        body: { email: email.trim(), display_name: name.trim(), password },
      });
      setPassword('');
      setRepeat('');
      setSent(true);
    } catch (error) {
      const code = extractCode(error);
      setFailure({ code, text: errorMessage(code, extractMessage(error)) });
    } finally {
      setPending(false);
    }
  };

  if (sent) {
    return (
      <div role="status" className={styles.success}>
        <p className="text-sm">
          Заявка отправлена. После одобрения войдите с этим адресом и паролем.
        </p>
        <Link
          href={accessHref('/signed-out', next)}
          className="text-sm text-text underline underline-offset-4"
        >
          Ко входу
        </Link>
      </div>
    );
  }

  return (
    <form onSubmit={(event) => void submit(event)} className="flex flex-col gap-[var(--s-5)]">
      <TextField
        label="Почта"
        type="email"
        name="email"
        autoComplete="email"
        inputMode="email"
        placeholder="name@company.ru"
        required
        value={email}
        onClear={() => setEmail('')}
        disabled={pending}
        onChange={(event) => setEmail(event.target.value)}
      />
      <TextField
        label="Имя и фамилия"
        placeholder="Иван Петров"
        name="name"
        autoComplete="name"
        required
        value={name}
        onClear={() => setName('')}
        disabled={pending}
        onChange={(event) => setName(event.target.value)}
      />
      <TextField
        label="Пароль"
        type="password"
        placeholder="Придумайте пароль"
        name="new-password"
        autoComplete="new-password"
        hint={`Не менее ${MIN_PASSWORD_LENGTH} символов`}
        required
        value={password}
        onClear={() => setPassword('')}
        disabled={pending}
        onChange={(event) => setPassword(event.target.value)}
      />
      <TextField
        label="Пароль ещё раз"
        type="password"
        placeholder="Повторите пароль"
        name="repeat-password"
        autoComplete="new-password"
        required
        value={repeat}
        onClear={() => setRepeat('')}
        disabled={pending}
        aria-invalid={mismatch || undefined}
        hint={mismatch ? 'Пароли не совпадают' : undefined}
        onChange={(event) => setRepeat(event.target.value)}
      />

      {failure && (
        <ErrorState title="Заявка не отправлена" code={failure.code} description={failure.text} />
      )}

      <Button
        type="submit"
        variant="primary"
        loading={pending}
        loadingLabel="Отправляем…"
        disabled={!canSubmit}
        className="max-md:h-[44px]"
      >
        Отправить заявку
        <SubmitArrow />
      </Button>
    </form>
  );
};

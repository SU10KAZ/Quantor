'use client';
import { useId, useRef, useState, type InputHTMLAttributes } from 'react';
import { IconEye, IconEyeOff, IconUser } from '@/components/ui/icons';
import { useHydrated } from '@/lib/use-hydrated';
import styles from './access.module.css';

interface ITextFieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: string;
  onClear?: () => void;
}

export const TextField = ({ label, hint, onClear, ...input }: ITextFieldProps) => {
  const hydrated = useHydrated();
  const row = useId();
  const id = input.id ?? row;
  const ref = useRef<HTMLInputElement>(null);
  const [shown, setShown] = useState(false);
  const password = input.type === 'password';
  const toggle = shown ? 'Скрыть' : 'Показать';
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{label}</label>
      <div className={styles.control}>
        {input.name === 'name' ? (
          <IconUser aria-hidden="true" />
        ) : (
          <svg
            aria-hidden="true"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinejoin="round"
          >
            {password ? (
              <>
                <rect x="4" y="10" width="16" height="11" rx="3" />
                <path d="M7 10V7a5 5 0 0 1 10 0v3M12 14v3" />
              </>
            ) : (
              <>
                <rect x="2" y="4.5" width="20" height="15" rx="3" />
                <path d="m3 6 9 7 9-7" />
              </>
            )}
          </svg>
        )}
        <input
          className="text-text"
          {...input}
          disabled={!hydrated || input.disabled}
          ref={ref}
          id={id}
          type={shown && password ? 'text' : input.type}
          aria-describedby={hint ? row + '-hint' : input['aria-describedby']}
        />
        {onClear && !!input.value && !input.disabled && !input.readOnly && (
          <button
            type="button"
            aria-label={'Очистить поле «' + label + '»'}
            onClick={() => {
              onClear();
              setShown(false);
              ref.current?.focus();
            }}
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinecap="round"
            >
              <path d="m6 6 12 12M6 18 18 6" />
            </svg>
          </button>
        )}
        {password && (
          <button
            type="button"
            aria-label={toggle + ' поле «' + label + '»'}
            disabled={input.disabled}
            onClick={() => {
              setShown(!shown);
              ref.current?.focus();
            }}
          >
            {shown ? <IconEyeOff /> : <IconEye />}
          </button>
        )}
      </div>
      {hint && (
        <small id={row + '-hint'} aria-live="polite">
          {hint}
        </small>
      )}
    </div>
  );
};

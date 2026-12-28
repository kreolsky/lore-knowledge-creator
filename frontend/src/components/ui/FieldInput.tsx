/**
 * ARCH: className accepts ONLY layout utilities (width, flex, margin).
 * Visual style (bg, border, color, font) is locked in the component.
 * Label is NOT part of the component — use composition (separate <span>/<label>).
 */

import { forwardRef } from 'react';
import type { ChangeEventHandler, KeyboardEventHandler, FocusEventHandler, MouseEventHandler, ClipboardEventHandler } from 'react';

interface FieldInputProps {
  className?: string;
  // Sits on a surface2 panel: takes the lighter surface tone so it still reads as a field;
  // the border takes it too, so the fill spans the full height beside a Button.
  onPanel?: boolean;
  // Toolbar padding (px-2) at the 30px height of the .sel-toolbar-btn beside it.
  compact?: boolean;
  // Rejected value: red border, so a field the caller will not submit reads as such.
  invalid?: boolean;
  value?: string;
  defaultValue?: string;
  onChange?: ChangeEventHandler<HTMLInputElement>;
  onKeyDown?: KeyboardEventHandler<HTMLInputElement>;
  onPaste?: ClipboardEventHandler<HTMLInputElement>;
  onBlur?: FocusEventHandler<HTMLInputElement>;
  onClick?: MouseEventHandler<HTMLInputElement>;
  placeholder?: string;
  title?: string;
  disabled?: boolean;
  readOnly?: boolean;
  type?: string;
  autoFocus?: boolean;
  autoComplete?: string;
  name?: string;
  maxLength?: number;
  inputMode?: 'none' | 'text' | 'decimal' | 'numeric' | 'tel' | 'search' | 'email' | 'url';
  'aria-label'?: string;
}

interface FieldTextareaProps {
  className?: string;
  // Swaps the locked neutral surface for warm (AI zero-chat experiment).
  highlight?: boolean;
  // Sits on a surface2 panel: takes the lighter surface tone so it still reads as a field;
  // the border takes it too, so the fill spans the full height beside a Button.
  onPanel?: boolean;
  // Monospace, smaller text — for code-like values (a pasted JSON workflow).
  mono?: boolean;
  value?: string;
  defaultValue?: string;
  onChange?: ChangeEventHandler<HTMLTextAreaElement>;
  onKeyDown?: KeyboardEventHandler<HTMLTextAreaElement>;
  onPaste?: ClipboardEventHandler<HTMLTextAreaElement>;
  placeholder?: string;
  disabled?: boolean;
  readOnly?: boolean;
  rows?: number;
  autoFocus?: boolean;
  name?: string;
  maxLength?: number;
}

const inputCls =
  'py-2 px-3 rounded-field border border-border bg-surface2 text-text font-inherit text-sm transition-[border-color] duration-150';

const textareaCls =
  `${inputCls} resize-y min-h-[80px] leading-[1.55]`;

export const FieldInput = forwardRef<HTMLInputElement, FieldInputProps>(
  function FieldInput({ className, onPanel, compact, invalid, ...props }, ref) {
    // h-[30px] pins the box to the md Button / Dropdown height so a row of them
    // lines up exactly; py-0 because the fixed height, not padding, sets it.
    // Inputs only — the textarea keeps its padding and content-driven height.
    const bg = onPanel ? ' !bg-surface !border-surface' : '';
    const height = compact ? ' h-[30px] !py-0 !px-2' : ' h-[30px] !py-0';
    const border = invalid ? ' !border-red focus:!border-red' : '';
    return <input ref={ref} aria-invalid={invalid || undefined} className={`${inputCls}${height}${bg}${border}${className ? ` ${className}` : ' w-full'}`} {...props} />;
  },
);

export const FieldTextarea = forwardRef<HTMLTextAreaElement, FieldTextareaProps>(
  function FieldTextarea({ className, highlight, onPanel, mono, ...props }, ref) {
    const bg = highlight
      ? ' !bg-[var(--zero-chat-field-bg)] !border-[var(--warm-sep)]'
      : onPanel ? ' !bg-surface !border-surface' : '';
    const font = mono ? ' font-mono !text-xs' : '';
    return <textarea ref={ref} className={`${textareaCls}${bg}${font}${className ? ` ${className}` : ' w-full'}`} {...props} />;
  },
);

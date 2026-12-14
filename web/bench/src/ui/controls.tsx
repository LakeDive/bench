import { ButtonHTMLAttributes, ReactNode, SelectHTMLAttributes, InputHTMLAttributes, forwardRef, KeyboardEvent } from 'react';
import { ChevronDown, ChevronsUpDown, ArrowDown, ArrowUp, Search } from 'lucide-react';

/* ------------------------------------------------------------------ shared class strings */

export const focusRing =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent';

export const fieldClass =
  'h-8 rounded-lg bg-surface border border-line text-[13px] text-fg placeholder:text-faint ' +
  'hover:border-line-strong focus:border-accent/60 focus:outline-none focus:ring-2 focus:ring-accent/20 transition-colors';

/* ------------------------------------------------------------------ Button */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
type ButtonSize = 'sm' | 'md';

const BTN_VARIANT: Record<ButtonVariant, string> = {
  primary: 'bg-accent text-on-accent hover:bg-accent-hover shadow-[inset_0_1px_0_rgb(255_255_255/0.25)]',
  secondary: 'bg-surface text-fg border border-line hover:border-line-strong hover:bg-raised',
  ghost: 'text-muted hover:text-fg hover:bg-raised',
  danger: 'bg-bad/10 text-bad border border-bad/25 hover:bg-bad/15',
};
const BTN_SIZE: Record<ButtonSize, string> = {
  sm: 'h-7 px-2.5 text-xs gap-1.5',
  md: 'h-8 px-3 text-[13px] gap-1.5',
};

export function buttonClass(variant: ButtonVariant = 'secondary', size: ButtonSize = 'md', extra = ''): string {
  return `inline-flex items-center justify-center font-medium rounded-lg whitespace-nowrap select-none transition-colors duration-150 disabled:opacity-45 disabled:pointer-events-none ${BTN_VARIANT[variant]} ${BTN_SIZE[size]} ${extra}`;
}

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: ButtonSize }
>(function Button({ variant = 'secondary', size = 'md', className = '', type = 'button', ...rest }, ref) {
  return <button ref={ref} type={type} className={buttonClass(variant, size, className)} {...rest} />;
});

/* ------------------------------------------------------------------ Chip (filter toggle) */

export function chipClass(active: boolean, extra = ''): string {
  return `inline-flex items-center gap-1.5 h-7 px-2.5 rounded-full text-xs font-medium whitespace-nowrap transition-colors duration-150 ${
    active
      ? 'bg-fg text-canvas'
      : 'bg-surface text-fg-2 border border-line hover:border-line-strong hover:text-fg'
  } ${extra}`;
}

export function Chip({
  active,
  children,
  className = '',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { active: boolean }) {
  return (
    <button type="button" aria-pressed={active} className={chipClass(active, className)} {...rest}>
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ Badge */

type BadgeTone = 'neutral' | 'accent' | 'good' | 'bad' | 'warn' | 'info';
const BADGE: Record<BadgeTone, string> = {
  neutral: 'bg-raised text-fg-2 ring-line',
  accent: 'bg-accent/10 text-accent-text ring-accent/20',
  good: 'bg-good/10 text-good ring-good/20',
  bad: 'bg-bad/10 text-bad ring-bad/20',
  warn: 'bg-warn/10 text-warn ring-warn/25',
  info: 'bg-info/10 text-info ring-info/20',
};

export function Badge({
  tone = 'neutral',
  children,
  className = '',
  title,
  icon,
}: {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
  title?: string;
  icon?: ReactNode;
}) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 h-5 px-1.5 rounded-md text-[11px] font-medium whitespace-nowrap ring-1 ring-inset ${BADGE[tone]} ${className}`}
    >
      {icon}
      {children}
    </span>
  );
}

/* ------------------------------------------------------------------ SegmentedControl */

export interface SegmentOption<T extends string> {
  value: T;
  label: ReactNode;
  icon?: ReactNode;
  title?: string;
}

/** Radio-group segmented control with arrow-key navigation. */
export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  ariaLabel,
  size = 'md',
  className = '',
}: {
  value: T;
  onChange: (v: T) => void;
  options: Array<SegmentOption<T>>;
  ariaLabel: string;
  size?: 'sm' | 'md';
  className?: string;
}) {
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const i = options.findIndex((o) => o.value === value);
    const n = options[(i + (e.key === 'ArrowRight' ? 1 : options.length - 1)) % options.length];
    onChange(n.value);
    (e.currentTarget.querySelector(`[data-seg="${n.value}"]`) as HTMLElement | null)?.focus();
  };
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      onKeyDown={onKey}
      className={`inline-flex max-w-full ld-scroll-x items-center gap-0.5 rounded-lg bg-raised/70 border border-line p-0.5 ${className}`}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            data-seg={o.value}
            tabIndex={active ? 0 : -1}
            title={o.title}
            onClick={() => onChange(o.value)}
            className={`inline-flex items-center gap-1.5 rounded-md font-medium whitespace-nowrap transition-all duration-150 ${
              size === 'sm' ? 'h-6 px-2 text-[11px]' : 'h-7 px-2.5 text-xs'
            } ${
              active
                ? 'bg-surface text-fg shadow-[0_1px_2px_rgb(0_0_0/0.25)] ring-1 ring-inset ring-line-strong'
                : 'text-muted hover:text-fg'
            }`}
          >
            {o.icon && <span className="hidden sm:inline-flex">{o.icon}</span>}
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ Select & search */

export function Select({
  className = '',
  children,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & { children: ReactNode }) {
  return (
    <div className={`relative inline-flex ${className}`}>
      <select
        {...rest}
        style={{ appearance: 'none', WebkitAppearance: 'none', MozAppearance: 'none', ...rest.style }}
        className={`${fieldClass} appearance-none w-full pl-2.5 pr-7 font-medium cursor-pointer`}
      >
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-faint" aria-hidden />
    </div>
  );
}

export function SearchInput({ className = '', ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <div className={`relative ${className}`}>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-faint" />
      <input type="search" {...rest} className={`${fieldClass} w-full pl-8 pr-2.5`} />
    </div>
  );
}

export function Checkbox({
  checked,
  onChange,
  children,
  className = '',
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={`inline-flex items-center gap-2 h-8 text-xs text-fg-2 select-none hover:text-fg ${className}`}>
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="w-3.5 h-3.5 rounded border-line-strong"
      />
      {children}
    </label>
  );
}

/* ------------------------------------------------------------------ Layout helpers */

export function PageHeader({
  title,
  description,
  icon,
  actions,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0">
        <h1 className="flex items-center gap-2.5 text-[22px] sm:text-[26px] leading-tight font-semibold tracking-[-0.02em] text-fg">
          {icon && (
            <span className="grid place-items-center w-8 h-8 rounded-lg bg-accent/10 text-accent-text ring-1 ring-inset ring-accent/20 [&>svg]:w-4 [&>svg]:h-4 shrink-0">
              {icon}
            </span>
          )}
          {title}
        </h1>
        {description && <p className="mt-1.5 text-sm text-muted max-w-3xl leading-relaxed">{description}</p>}
        {children}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div>}
    </div>
  );
}

/** Filter/toolbar row inside a card. */
export function Toolbar({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`ld-card p-2.5 flex flex-wrap items-center gap-2 ${className}`}>{children}</div>;
}

/* ------------------------------------------------------------------ Sortable table header */

export function SortHeader({
  label,
  active,
  desc,
  onClick,
  align = 'left',
  className = '',
  title,
}: {
  label: ReactNode;
  active: boolean;
  desc: boolean;
  onClick: () => void;
  align?: 'left' | 'right';
  className?: string;
  title?: string;
}) {
  const Icon = !active ? ChevronsUpDown : desc ? ArrowDown : ArrowUp;
  return (
    <th
      scope="col"
      aria-sort={active ? (desc ? 'descending' : 'ascending') : 'none'}
      className={`px-3 h-9 font-medium ${align === 'right' ? 'text-right' : 'text-left'} ${className}`}
    >
      <button
        type="button"
        onClick={onClick}
        title={title}
        className={`group inline-flex items-center gap-1 rounded transition-colors ${
          align === 'right' ? 'flex-row-reverse' : ''
        } ${active ? 'text-fg' : 'text-muted hover:text-fg'}`}
      >
        {label}
        <Icon className={`w-3 h-3 ${active ? 'text-accent-text' : 'opacity-0 group-hover:opacity-60'} transition-opacity`} />
      </button>
    </th>
  );
}

/* ------------------------------------------------------------------ Shortened, copyable identifiers */

/**
 * Long config ids such as `baseline-9416c945ebc47ccf026557e5455c57/default` are shortened
 * to `baseline-9416c94…/default`; the full value stays in the title and is copied on click.
 */
export function shortId(id: string, keep = 7): string {
  return id.replace(/\b([0-9a-f]{7})[0-9a-f]{5,}\b/gi, (_, h: string) => `${h.slice(0, keep)}…`);
}

export function MonoId({ value, className = '' }: { value: string; className?: string }) {
  return (
    <span className={`font-mono text-[12px] ${className}`} title={value}>
      {shortId(value)}
    </span>
  );
}

export const thClass = 'px-3 h-9 font-medium text-muted text-left';
export const tableHeadClass = 'sticky top-0 z-10 bg-surface-2/95 backdrop-blur text-xs border-b border-line';

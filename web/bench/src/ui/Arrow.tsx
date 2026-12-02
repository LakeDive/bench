import { ArrowRight } from 'lucide-react';

/** Inline "from → to" arrow drawn as an icon so it renders the same with every font. */
export function Arrow({ className = '' }: { className?: string }) {
  return <ArrowRight className={`inline w-3 h-3 shrink-0 opacity-70 ${className}`} aria-label="to" />;
}

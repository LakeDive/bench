import { MouseEvent, useEffect, useMemo, useState } from 'react';
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, ArrowRight, BookOpen, ExternalLink } from 'lucide-react';
import { copyText, usePageTitle } from '../export';
import { renderDoc } from '../docs/markdown';
import { DEFAULT_DOC, DOC_GROUPS, DOC_PAGES, LEGACY_TABS, pageOfFile } from '../docs/pages';

const REPO_DOCS = 'https://github.com/LakeDive/bench/blob/main/docs/';

function scrollToId(id: string, smooth = false) {
  document.getElementById(id)?.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto' });
}

/** The docs: the repository's docs/*.md files, one page each, with a sidebar and an "On this page" list. */
export function DocsPage() {
  const { slug } = useParams();
  const [params] = useSearchParams();
  const { hash } = useLocation();
  const navigate = useNavigate();

  const legacy = params.get('tab');
  const page = DOC_PAGES.find((p) => p.slug === (slug ?? DEFAULT_DOC));
  const doc = useMemo(() => (page ? renderDoc(page.source, pageOfFile) : null), [page]);
  usePageTitle(doc ? `${doc.title} · Docs` : 'Docs');

  const [active, setActive] = useState('');

  // Open the heading of the address's #anchor once the page is in place.
  useEffect(() => {
    if (hash) requestAnimationFrame(() => scrollToId(decodeURIComponent(hash.slice(1))));
  }, [hash, page]);

  // Highlight the section being read in "On this page".
  useEffect(() => {
    if (!doc || doc.toc.length === 0) return;
    const ids = doc.toc.map((t) => t.id);
    const onScroll = () => {
      let current = ids[0];
      for (const id of ids) {
        const el = document.getElementById(id);
        if (el && el.getBoundingClientRect().top < 120) current = id;
      }
      setActive(current);
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, [doc]);

  if (!slug && legacy && LEGACY_TABS[legacy]) return <Navigate to={`/docs/${LEGACY_TABS[legacy]}`} replace />;
  if (!page || !doc) return <Navigate to="/docs" replace />;

  const index = DOC_PAGES.indexOf(page);
  const prev = DOC_PAGES[index - 1];
  const next = DOC_PAGES[index + 1];
  const group = DOC_GROUPS.find((g) => g.pages.includes(page));

  // Copy buttons, links to other docs pages and in-page anchors, all inside the rendered markdown.
  const onClick = async (e: MouseEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    const copy = target.closest<HTMLButtonElement>('button[data-copy]');
    if (copy) {
      const code = copy.closest('.ld-doc-code')?.querySelector('code')?.textContent ?? '';
      const label = copy.querySelector('span');
      if ((await copyText(code)) && label) {
        copy.dataset.copied = 'true';
        label.textContent = 'Copied';
        setTimeout(() => {
          delete copy.dataset.copied;
          label.textContent = 'Copy';
        }, 1800);
      }
      return;
    }
    const a = target.closest<HTMLAnchorElement>('a');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    const href = a.getAttribute('href') ?? '';
    if (href.startsWith('#')) {
      e.preventDefault();
      scrollToId(decodeURIComponent(href.slice(1)), true);
      window.history.replaceState(window.history.state, '', href);
    } else if (a.hasAttribute('data-internal')) {
      e.preventDefault();
      navigate(href);
    }
  };

  return (
    <div className="lg:grid lg:grid-cols-[13.5rem_minmax(0,1fr)] xl:grid-cols-[13.5rem_minmax(0,1fr)_12.5rem] lg:gap-10">
      {/* Every page, by group. On small screens a menu above the page instead. */}
      <aside className="hidden lg:block">
        <nav aria-label="Docs" className="sticky top-20 space-y-6 text-sm">
          <Link to="/docs" className="flex items-center gap-2 font-semibold text-fg">
            <BookOpen className="w-4 h-4 text-accent-text" aria-hidden />
            Documentation
          </Link>
          {DOC_GROUPS.map((g) => (
            <div key={g.title} className="space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-faint">{g.title}</div>
              <ul className="border-l border-line">
                {g.pages.map((p) => {
                  const current = p === page;
                  return (
                    <li key={p.slug}>
                      <Link
                        to={`/docs/${p.slug}`}
                        aria-current={current ? 'page' : undefined}
                        className={`-ml-px block border-l pl-3 py-1.5 transition-colors ${
                          current
                            ? 'border-accent text-accent-text font-medium'
                            : 'border-transparent text-muted hover:text-fg hover:border-line-strong'
                        }`}
                      >
                        {p.label}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>
      </aside>

      <div className="lg:hidden mb-6">
        <label className="block text-xs text-muted mb-1.5" htmlFor="docs-page">
          Documentation
        </label>
        <select
          id="docs-page"
          value={page.slug}
          onChange={(e) => navigate(`/docs/${e.target.value}`)}
          className="w-full h-10 rounded-lg border border-line bg-surface px-3 text-sm text-fg"
        >
          {DOC_GROUPS.map((g) => (
            <optgroup key={g.title} label={g.title}>
              {g.pages.map((p) => (
                <option key={p.slug} value={p.slug}>
                  {p.label}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </div>

      <article className="min-w-0 max-w-3xl">
        <div className="text-xs text-faint mb-2">{group?.title}</div>
        <h1 className="text-[28px] sm:text-[32px] leading-tight font-semibold tracking-[-0.02em] text-fg">{doc.title}</h1>
        <div className="ld-doc mt-5" onClick={onClick} dangerouslySetInnerHTML={{ __html: doc.html }} />

        <div className="mt-12 pt-6 border-t border-line space-y-6">
          <div className="grid gap-3 sm:grid-cols-2">
            {prev ? (
              <Link to={`/docs/${prev.slug}`} className="ld-card-interactive px-4 py-3 block">
                <span className="flex items-center gap-1 text-xs text-muted">
                  <ArrowLeft className="w-3.5 h-3.5" aria-hidden /> Previous
                </span>
                <span className="mt-0.5 block text-sm font-medium text-fg">{prev.label}</span>
              </Link>
            ) : (
              <span className="hidden sm:block" />
            )}
            {next && (
              <Link to={`/docs/${next.slug}`} className="ld-card-interactive px-4 py-3 block sm:text-right">
                <span className="flex items-center gap-1 text-xs text-muted sm:justify-end">
                  Next <ArrowRight className="w-3.5 h-3.5" aria-hidden />
                </span>
                <span className="mt-0.5 block text-sm font-medium text-fg">{next.label}</span>
              </Link>
            )}
          </div>
          <a
            href={`${REPO_DOCS}${page.file}`}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-fg"
          >
            Edit this page on GitHub <ExternalLink className="w-3 h-3" aria-hidden />
          </a>
        </div>
      </article>

      <aside className="hidden xl:block">
        {doc.toc.length > 1 && (
          <nav aria-label="On this page" className="sticky top-20 text-[13px] max-h-[calc(100vh-6rem)] overflow-y-auto">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-faint mb-2">On this page</div>
            <ul className="space-y-1">
              {doc.toc.map((t) => (
                <li key={t.id} className={t.depth === 3 ? 'pl-3' : ''}>
                  <a
                    href={`#${t.id}`}
                    onClick={(e) => {
                      e.preventDefault();
                      scrollToId(t.id, true);
                      window.history.replaceState(window.history.state, '', `#${t.id}`);
                    }}
                    className={`block py-0.5 leading-snug transition-colors ${
                      active === t.id ? 'text-accent-text' : 'text-muted hover:text-fg'
                    }`}
                  >
                    {t.text}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
        )}
      </aside>
    </div>
  );
}

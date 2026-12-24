import { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { siteForge } from '../forge';
import { SiteIndex } from '../types';
import { useJson } from '../utils';

/** A link to the request page; nothing on a site that takes no requests. */
export function RequestLink({ to = '/request', children, ...rest }: { to?: string; className?: string; 'aria-label'?: string; children: ReactNode }) {
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  return siteForge(index) ? <Link to={to} {...rest}>{children}</Link> : null;
}

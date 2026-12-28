import { ArrowRight, ChevronRight } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

type TileProps = {
  icon: ReactNode;
  title: string;
  count?: number;
  link: { to: string; label: string };
  children: ReactNode;
};

/** A titled card with a "View all" link. */
export function Tile({ icon, title, count, link, children }: TileProps) {
  return (
    <section className="card tile" aria-label={title}>
      <header className="tile__head">
        {icon}
        <h2>{title}</h2>
        {count !== undefined && count > 0 && <span className="tile__count">{count}</span>}
        <Link to={link.to} className="tile__link" aria-label={`${title}: ${link.label}`}>
          {link.label}
          <ArrowRight size={15} strokeWidth={1.8} aria-hidden="true" />
        </Link>
      </header>
      {children}
    </section>
  );
}

type StatProps = { to: string; icon: ReactNode; title: string; note: string };

/** One number with a short note, linking to its page. */
export function Stat({ to, icon, title, note }: StatProps) {
  return (
    <Link to={to} className="card stat">
      {icon}
      <span className="stat__text">
        <strong>{title}</strong>
        <span>{note}</span>
      </span>
      <ChevronRight size={16} strokeWidth={1.8} aria-hidden="true" />
    </Link>
  );
}

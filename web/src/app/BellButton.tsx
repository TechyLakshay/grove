import { Bell } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { markBellRead } from '../api/client';
import type { BellItem } from '../api/types';
import { formatWhen } from '../lib/format';
import { useAppData } from './appData';
import './BellButton.css';

const MAX_BADGE = 9;

/** The bell: how much is unread, and on click everything Grove said unasked. */
export function BellButton({ className }: { className: string }) {
  const { bell } = useAppData();
  const [open, setOpen] = useState(false);
  // What was unread when the bell was opened keeps its dot until it is closed.
  const [newIds, setNewIds] = useState<number[]>([]);
  const wrapper = useRef<HTMLDivElement>(null);
  useCloseOutside(open, wrapper, () => setOpen(false));
  const unread = bell.status === 'ready' ? bell.data.unread : 0;

  function toggle() {
    if (!open && bell.status === 'ready') {
      const { items } = bell.data;
      setNewIds(items.filter((item) => !item.is_read).map((item) => item.id));
      if (unread > 0 && items[0]) {
        // If it fails, the count simply comes back with the next look.
        markBellRead(items[0].id).then(bell.reload, () => undefined);
      }
    }
    setOpen(!open);
  }

  return (
    <div className="bell" ref={wrapper}>
      <button
        type="button"
        className={className}
        aria-label={unread > 0 ? `Notifications, ${unread} new` : 'Notifications'}
        aria-expanded={open}
        title="Notifications"
        onClick={toggle}
      >
        <Bell size={19} strokeWidth={1.9} aria-hidden="true" />
        {unread > 0 && (
          <span className="bell__badge" aria-hidden="true">
            {unread > MAX_BADGE ? `${MAX_BADGE}+` : unread}
          </span>
        )}
      </button>
      {open && <BellPanel newIds={newIds} onClose={() => setOpen(false)} />}
    </div>
  );
}

function BellPanel({ newIds, onClose }: { newIds: number[]; onClose: () => void }) {
  const { bell } = useAppData();
  return (
    <section className="bell__panel" aria-label="Notifications">
      <h2 className="bell__title">Notifications</h2>
      {bell.status === 'ready' && !bell.data.worker_running && (
        <p className="bell__warning" role="alert">
          Grove&apos;s background worker is off, so triggers, reminders and jobs are not running.
        </p>
      )}
      {bell.status === 'error' && <p className="bell__empty">{bell.message}</p>}
      {bell.status === 'ready' && bell.data.items.length === 0 && (
        <p className="bell__empty">
          Nothing yet. When a trigger fires or a job is done, you will see it here.
        </p>
      )}
      {bell.status === 'ready' && bell.data.items.length > 0 && (
        <ul className="bell__list">
          {bell.data.items.map((item) => (
            <li key={item.id}>
              <BellRow item={item} isNew={newIds.includes(item.id)} onOpen={onClose} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function BellRow({ item, isNew, onOpen }: { item: BellItem; isNew: boolean; onOpen: () => void }) {
  const content = (
    <>
      <span className="bell__text">{item.text}</span>
      <span className="bell__when">
        {isNew && <span className="bell__dot" aria-label="New" role="img" />}
        {formatWhen(item.created_at)}
      </span>
    </>
  );
  // Its chat may have been deleted; then there is nothing to open.
  if (item.conversation_id === null) return <div className="bell__row">{content}</div>;
  return (
    <Link to={`/chat/${item.conversation_id}`} className="bell__row" onClick={onOpen}>
      {content}
    </Link>
  );
}

/** Closes the panel on Escape or a click anywhere else. */
function useCloseOutside(
  open: boolean,
  wrapper: React.RefObject<HTMLDivElement | null>,
  close: () => void,
) {
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') close();
    };
    const onPointer = (event: PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) close();
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onPointer);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onPointer);
    };
  });
}

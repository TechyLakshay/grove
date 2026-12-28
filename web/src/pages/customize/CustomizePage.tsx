import { ChevronLeft, ChevronRight, Egg, Smile, X } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { errorMessage, saveAppearance } from '../../api/client';
import type { Appearance, MascotKind } from '../../api/types';
import { useAppData } from '../../app/appData';
import { Mascot, type MascotMood } from '../../components/Mascot';
import './CustomizePage.css';

const COLORS: [string, string][] = [
  ['#4CCB98', 'Grove green'],
  ['#3BA9F5', 'Sky blue'],
  ['#FFC83D', 'Sunflower'],
  ['#D96BD6', 'Orchid'],
  ['#A9CF2A', 'Lime'],
  ['#FF7A6B', 'Coral'],
  ['#9C8CF2', 'Lavender'],
  ['#A9B3C6', 'Pebble grey'],
];
// The moods the preview can show, as the owner would say them.
const MOODS: [MascotMood, string][] = [
  ['idle', 'Relaxed'],
  ['thinking', 'Thinking'],
  ['waiting', 'Waiting'],
  ['happy', 'Happy'],
  ['oops', 'Oops'],
];

const CHARACTERS: [MascotKind, string][] = [
  ['sprout', 'Sprout'],
  ['acorn', 'Acorn'],
  ['mushroom', 'Mushroom'],
  ['firefly', 'Firefly'],
  ['cactus', 'Cactus'],
  ['pebble', 'Pebble'],
];
const PETS: [MascotKind, string][] = [
  ['fox', 'Pixel fox'],
  ['owl', 'Pixel owl'],
  ['frog', 'Pixel frog'],
  ['bunny', 'Pixel bunny'],
];
const NAME_MAX = 20;
const TILE_SIZE = 70;
const PREVIEW_SIZE = 220;

/** The "Customize your Grove" dialog: colour, character or pet, and name. */
export function CustomizePage() {
  const navigate = useNavigate();
  const { appearance, setAppearance } = useAppData();
  // The draft starts from the saved look; the server's look may arrive a moment later.
  const [draft, setDraft] = useState<Appearance | null>(null);
  // Which mood the preview shows; the count restarts one-off moves (a hop) on each click.
  const [preview, setPreview] = useState<{ mood: MascotMood; count: number }>({
    mood: 'idle',
    count: 0,
  });
  const current = draft ?? appearance;
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') navigate('/');
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [navigate]);

  function change(part: Partial<Appearance>) {
    setDraft({ ...current, ...part });
    setSaved(false);
  }

  async function save() {
    const name = current.name.trim();
    if (name === '') return setError('Give your assistant a name.');
    setSaving(true);
    setError(null);
    try {
      const result = await saveAppearance({ ...current, name });
      setAppearance(result);
      setDraft(result);
      setSaved(true);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  const chosen = [...CHARACTERS, ...PETS].find(([kind]) => kind === current.kind);
  return (
    <div className="customize">
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="customize-title"
        className="customize__dialog"
      >
        <div className="customize__choices">
          <h1 id="customize-title" className="customize__title">
            Customize your Grove
          </h1>
          <ColorRow value={current.color} onPick={(color) => change({ color })} />
          <TileRow
            title="Characters"
            items={CHARACTERS}
            current={current}
            onPick={(kind) => change({ kind })}
            makeOwn={{
              label: 'Make your own character (coming soon)',
              icon: <Smile size={30} strokeWidth={1.8} aria-hidden="true" />,
            }}
          />
          <TileRow
            title="Pets"
            items={PETS}
            current={current}
            onPick={(kind) => change({ kind })}
            makeOwn={{
              label: 'Hatch a new pet (coming soon)',
              icon: <Egg size={30} strokeWidth={1.8} aria-hidden="true" />,
            }}
          />
        </div>
        <div className="customize__preview">
          <Link to="/" aria-label="Close" className="customize__close">
            <X size={18} strokeWidth={2} aria-hidden="true" />
          </Link>
          <label htmlFor="grove-name" className="sr-only">
            Your assistant's name
          </label>
          <input
            id="grove-name"
            className="customize__name"
            value={current.name}
            maxLength={NAME_MAX}
            onChange={(event) => change({ name: event.target.value })}
            style={{ borderColor: current.color }}
          />
          <div className="customize__stage">
            <div
              className="customize__halo"
              aria-hidden="true"
              style={{
                background: `radial-gradient(closest-side, ${current.color} 0%, rgba(0,0,0,0) 100%)`,
              }}
            />
            <Mascot
              key={`${preview.mood}-${preview.count}`}
              kind={current.kind}
              color={current.color}
              size={PREVIEW_SIZE}
              mood={preview.mood}
            />
          </div>
          <div className="customize__moods" role="group" aria-label="Preview a mood">
            {MOODS.map(([mood, label]) => (
              <button
                key={mood}
                type="button"
                aria-pressed={preview.mood === mood}
                className={preview.mood === mood ? 'mood-chip mood-chip--on' : 'mood-chip'}
                onClick={() => setPreview((last) => ({ mood, count: last.count + 1 }))}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="customize__caption">
            {current.name.trim() || 'Your assistant'} the{' '}
            {chosen ? chosen[1].toLowerCase() : 'sprout'}. The name shows everywhere in the app; the
            character shows only here.
          </p>
          {error && (
            <p className="inline-error" role="alert">
              {error}
            </p>
          )}
          <button type="button" className="customize__save" onClick={save} disabled={saving}>
            {saving ? 'Saving…' : saved ? 'Saved ✓' : 'Save'}
          </button>
        </div>
      </section>
    </div>
  );
}

function ColorRow({ value, onPick }: { value: string; onPick: (color: string) => void }) {
  return (
    <ScrollRow title="Colors" previousLabel="Previous colors" nextLabel="More colors">
      {COLORS.map(([hex, label]) => {
        const pressed = hex.toLowerCase() === value.toLowerCase();
        return (
          <button
            key={hex}
            type="button"
            aria-label={label}
            aria-pressed={pressed}
            onClick={() => onPick(hex)}
            className={pressed ? 'color-swatch color-swatch--on' : 'color-swatch'}
          >
            <span style={{ borderColor: hex }} />
          </button>
        );
      })}
    </ScrollRow>
  );
}

type TileRowProps = {
  title: string;
  items: [MascotKind, string][];
  current: Appearance;
  onPick: (kind: MascotKind) => void;
  makeOwn: { label: string; icon: ReactNode };
};

function TileRow({ title, items, current, onPick, makeOwn }: TileRowProps) {
  const lower = title.toLowerCase();
  return (
    <ScrollRow title={title} previousLabel={`Previous ${lower}`} nextLabel={`More ${lower}`}>
      <button
        type="button"
        className="make-own"
        aria-label={makeOwn.label}
        title="Coming soon"
        disabled
      >
        {makeOwn.icon}
      </button>
      {items.map(([kind, label]) => (
        <button
          key={kind}
          type="button"
          aria-label={label}
          aria-pressed={kind === current.kind}
          onClick={() => onPick(kind)}
          className={kind === current.kind ? 'mascot-tile mascot-tile--on' : 'mascot-tile'}
        >
          <Mascot kind={kind} color={current.color} size={TILE_SIZE} animated={false} />
        </button>
      ))}
    </ScrollRow>
  );
}

type ScrollRowProps = {
  title: string;
  previousLabel: string;
  nextLabel: string;
  children: ReactNode;
};

/** A titled row of choices with ‹ › buttons that scroll it sideways. */
function ScrollRow({ title, previousLabel, nextLabel, children }: ScrollRowProps) {
  const rowRef = useRef<HTMLDivElement>(null);
  const scroll = (direction: number) => {
    const row = rowRef.current;
    row?.scrollBy?.({ left: direction * row.clientWidth * 0.8, behavior: 'smooth' });
  };
  return (
    <div className="choice-group">
      <div className="choice-group__head">
        <h2>{title}</h2>
        <button
          type="button"
          aria-label={previousLabel}
          className="choice-group__arrow"
          onClick={() => scroll(-1)}
        >
          <ChevronLeft size={18} aria-hidden="true" />
        </button>
        <button
          type="button"
          aria-label={nextLabel}
          className="choice-group__arrow"
          onClick={() => scroll(1)}
        >
          <ChevronRight size={18} aria-hidden="true" />
        </button>
      </div>
      <div ref={rowRef} className="choice-group__row">
        {children}
      </div>
    </div>
  );
}

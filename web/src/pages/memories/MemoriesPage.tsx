import { Pencil, Pin, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  changeMemory,
  deleteMemory,
  deleteSkill,
  errorMessage,
  getMemories,
  getProfile,
  getSkills,
  saveProfile,
} from '../../api/client';
import type { MemoryItem, Profile, Skill } from '../../api/types';
import { PageFrame } from '../../app/AppShell';
import { ConfirmDelete } from '../../components/ConfirmDelete';
import { Chip, EmptyState, ErrorNote, Skeleton, type ChipTone } from '../../components/ui';
import { formatShortDate, plural } from '../../lib/format';
import { useLoad, type Loaded } from '../../lib/useLoad';
import type { ChatLocationState } from '../chat/ChatPage';
import './MemoriesPage.css';

// Starts the setup interview; the same words as SETUP_REQUEST in grove/memory/preferences.py.
const SETUP_REQUEST = "Let's do the setup: ask me your questions, so you get to know me.";
const MAX_MEMORY_LENGTH = 300;

const KIND_CHIPS: Record<string, { tone: ChipTone; label: string }> = {
  semantic: { tone: 'plain', label: 'Fact' },
  episodic: { tone: 'violet', label: 'Event' },
};

/** What Grove remembers, and the owner's own "About me" text. */
export function MemoriesPage() {
  const profile = useLoad(getProfile);
  const memories = useLoad(getMemories);
  const skills = useLoad(getSkills);
  return (
    <PageFrame>
      <div>
        <h1 className="page-title">Memories</h1>
        <p className="page-lead">
          What Grove knows about you. Only lasting facts are kept: moods, chores and one-off plans
          never are.
        </p>
      </div>
      <div className="memories-layout">
        <section className="card memories-card memories-card--about">
          {profile.status === 'loading' && <Skeleton rows={3} label="Loading your profile" />}
          {profile.status === 'error' && (
            <ErrorNote message={profile.message} onRetry={profile.reload} />
          )}
          {profile.status === 'ready' && (
            <AboutMe profile={profile.data} onSaved={(saved) => profile.update(() => saved)} />
          )}
        </section>
        <section className="card memories-card memories-card--facts">
          <MemoryList memories={memories} />
        </section>
        <section className="card memories-card memories-card--facts">
          <SkillList skills={skills} />
        </section>
      </div>
    </PageFrame>
  );
}

function AboutMe({ profile, onSaved }: { profile: Profile; onSaved: (profile: Profile) => void }) {
  const [text, setText] = useState(profile.about);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const changed = text !== profile.about;
  const navigate = useNavigate();

  function startSetup() {
    const state: ChatLocationState = { draft: SETUP_REQUEST };
    navigate('/chat', { state });
  }

  async function save() {
    setBusy(true);
    setMessage(null);
    try {
      const saved = await saveProfile(text);
      onSaved(saved);
      setText(saved.about);
      setMessage({ ok: true, text: 'Saved.' });
    } catch (caught) {
      setMessage({ ok: false, text: errorMessage(caught) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="memories-card__head">
        <h2 className="memories-card__title">About me</h2>
        <Chip tone="plain">Written by you</Chip>
      </div>
      <p className="memories-card__lead">
        Grove reads this before every reply. It only adds your answers to its setup questions.
      </p>
      <label htmlFor="about" className="sr-only">
        About me
      </label>
      <textarea
        id="about"
        rows={9}
        className="about-text"
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <div className="memories-card__actions">
        <button type="button" className="btn-primary" onClick={save} disabled={busy || !changed}>
          {busy ? 'Saving…' : 'Save'}
        </button>
        <button
          type="button"
          className="btn-secondary"
          onClick={() => setText(profile.about)}
          disabled={busy || !changed}
        >
          Undo changes
        </button>
        <button type="button" className="btn-secondary" onClick={startSetup} disabled={changed}>
          Let Grove ask me
        </button>
        {message && (
          <p className={message.ok ? 'inline-ok' : 'inline-error'} role="status">
            {message.text}
          </p>
        )}
      </div>
      <Preferences preferences={profile.preferences} />
    </>
  );
}

function Preferences({ preferences }: { preferences: Profile['preferences'] }) {
  return (
    <div className="preferences">
      <h3 className="memories-card__subtitle">Preferences Grove learned</h3>
      {preferences.length === 0 ? (
        <p className="memories-card__lead">None yet. Grove adds them as it gets to know you.</p>
      ) : (
        <dl className="preferences__list">
          {preferences.map((preference) => (
            <div key={preference.key} className="preferences__row">
              <dt>{preference.key}</dt>
              <dd>{preference.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function MemoryList({ memories }: { memories: Loaded<MemoryItem[]> }) {
  const [search, setSearch] = useState('');
  const [error, setError] = useState<string | null>(null);
  const all = memories.status === 'ready' ? memories.data : [];
  const needle = search.trim().toLowerCase();
  const shown =
    needle === '' ? all : all.filter((memory) => memory.content.toLowerCase().includes(needle));

  async function change(memory: MemoryItem, changes: Partial<MemoryItem>) {
    setError(null);
    try {
      const saved = await changeMemory(memory.id, changes);
      memories.update((list) => list.map((item) => (item.id === saved.id ? saved : item)));
      return true;
    } catch (caught) {
      setError(`Couldn't change that. ${errorMessage(caught)}`);
      return false;
    }
  }

  async function forget(memory: MemoryItem) {
    setError(null);
    try {
      await deleteMemory(memory.id);
      memories.update((list) => list.filter((item) => item.id !== memory.id));
    } catch (caught) {
      setError(`Couldn't forget that. ${errorMessage(caught)}`);
    }
  }

  return (
    <>
      <div className="memories-card__head memories-card__head--wrap">
        <h2 className="memories-card__title">Learned from chats</h2>
        {memories.status === 'ready' && (
          <span className="memories-count">{plural(all.length, 'memory', 'memories')}</span>
        )}
        <label htmlFor="memory-search" className="sr-only">
          Search memories
        </label>
        <input
          id="memory-search"
          className="search-input memories-search"
          placeholder="Search memories"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>
      {error && <ErrorNote message={error} />}
      {memories.status === 'loading' && <Skeleton rows={4} label="Loading memories" />}
      {memories.status === 'error' && (
        <ErrorNote message={memories.message} onRetry={memories.reload} />
      )}
      {memories.status === 'ready' && all.length === 0 && (
        <EmptyState>Nothing remembered yet. Grove learns lasting facts as you chat.</EmptyState>
      )}
      {memories.status === 'ready' && all.length > 0 && shown.length === 0 && (
        <EmptyState>No memory matches "{search}".</EmptyState>
      )}
      {shown.map((memory) => (
        <MemoryRow
          key={memory.id}
          memory={memory}
          onChange={(changes) => change(memory, changes)}
          onForget={() => forget(memory)}
        />
      ))}
    </>
  );
}

type MemoryRowProps = {
  memory: MemoryItem;
  // Resolves to false when saving failed.
  onChange: (changes: Partial<MemoryItem>) => Promise<boolean>;
  onForget: () => Promise<void>;
};

function MemoryRow({ memory, onChange, onForget }: MemoryRowProps) {
  // The text being edited; null when not editing.
  const [draft, setDraft] = useState<string | null>(null);
  const kind = KIND_CHIPS[memory.kind] ?? { tone: 'plain', label: memory.kind };
  if (draft !== null) {
    return (
      <form
        className="memory-row"
        onSubmit={async (event) => {
          event.preventDefault();
          if (await onChange({ content: draft.trim() })) setDraft(null);
        }}
      >
        <input
          className="search-input memory-row__text"
          aria-label="Memory text"
          autoFocus
          maxLength={MAX_MEMORY_LENGTH}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button
          type="submit"
          className="btn-small"
          aria-label="Save memory"
          disabled={draft.trim() === ''}
        >
          Save
        </button>
        <button type="button" className="btn-small" onClick={() => setDraft(null)}>
          Cancel
        </button>
      </form>
    );
  }
  return (
    <div className="memory-row">
      <div className="memory-row__text">
        <div className="memory-row__content">{memory.content}</div>
        <div className="memory-row__when">
          Learned {formatShortDate(memory.created_at)}
          {memory.conversation_id !== null && (
            <>
              {' in '}
              <Link to={`/chat/${memory.conversation_id}`}>this chat</Link>
            </>
          )}
        </div>
      </div>
      <Chip tone={kind.tone}>{kind.label}</Chip>
      <button
        type="button"
        className="memory-row__button"
        aria-label={`Pin: ${memory.content}`}
        aria-pressed={memory.pinned}
        title="Pinned memories are used in every chat"
        onClick={() => onChange({ pinned: !memory.pinned })}
      >
        <Pin size={14} strokeWidth={2} aria-hidden="true" />
      </button>
      <button
        type="button"
        className="memory-row__button"
        aria-label={`Edit: ${memory.content}`}
        onClick={() => setDraft(memory.content)}
      >
        <Pencil size={14} strokeWidth={2} aria-hidden="true" />
      </button>
      <ConfirmDelete
        label={`Forget: ${memory.content}`}
        onConfirm={onForget}
        triggerClassName="memory-row__button"
        trigger={<Trash2 size={14} strokeWidth={2} aria-hidden="true" />}
      />
    </div>
  );
}

function SkillList({ skills }: { skills: Loaded<Skill[]> }) {
  const [error, setError] = useState<string | null>(null);

  async function remove(skill: Skill) {
    setError(null);
    try {
      await deleteSkill(skill.id);
      skills.update((list) => list.filter((item) => item.id !== skill.id));
    } catch (caught) {
      setError(`Couldn't delete that. ${errorMessage(caught)}`);
    }
  }

  return (
    <>
      <h2 className="memories-card__title">Skills</h2>
      <p className="memories-card__lead">
        When you give a 👍 to a task that took several steps, Grove saves how it did it and does it
        the same way next time.
      </p>
      {error && <ErrorNote message={error} />}
      {skills.status === 'loading' && <Skeleton rows={2} label="Loading skills" />}
      {skills.status === 'error' && <ErrorNote message={skills.message} onRetry={skills.reload} />}
      {skills.status === 'ready' && skills.data.length === 0 && <EmptyState>None yet.</EmptyState>}
      {skills.status === 'ready' &&
        skills.data.map((skill) => (
          <div key={skill.id} className="memory-row">
            <details className="memory-row__text">
              <summary className="memory-row__content">{skill.name}</summary>
              <p className="memory-row__when">{skill.when}</p>
              <ol className="skill-steps">
                {skill.steps.map((step, index) => (
                  <li key={index}>{step}</li>
                ))}
              </ol>
            </details>
            <ConfirmDelete
              label={`Delete skill: ${skill.name}`}
              onConfirm={() => remove(skill)}
              triggerClassName="memory-row__button"
              trigger={<Trash2 size={14} strokeWidth={2} aria-hidden="true" />}
            />
          </div>
        ))}
    </>
  );
}

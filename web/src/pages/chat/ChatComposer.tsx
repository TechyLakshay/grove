import { ArrowUp, Square } from 'lucide-react';
import { useState, type FormEvent } from 'react';

type ChatComposerProps = {
  name: string;
  streaming: boolean;
  onSend: (text: string) => Promise<void>;
  onStop: () => void;
};

/** The message box at the bottom of the chat, with Send (or Stop while Grove is replying). */
export function ChatComposer({ name, streaming, onSend, onStop }: ChatComposerProps) {
  const [text, setText] = useState('');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (streaming || text.trim() === '') return;
    void onSend(text);
    setText('');
  }

  return (
    <div className="chat__composer">
      <form className="pill-form chat__form" onSubmit={submit}>
        <label htmlFor="message" className="sr-only">
          Message {name}
        </label>
        <input
          id="message"
          placeholder="Send a message"
          autoComplete="off"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {streaming ? (
          <button
            type="button"
            className="send-button chat__stop"
            aria-label="Stop the reply"
            onClick={onStop}
          >
            <Square size={14} strokeWidth={2.4} fill="currentColor" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="submit"
            className="send-button"
            aria-label="Send"
            disabled={text.trim() === ''}
          >
            <ArrowUp size={18} strokeWidth={2.2} aria-hidden="true" />
          </button>
        )}
      </form>
    </div>
  );
}

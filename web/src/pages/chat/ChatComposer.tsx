import { ArrowUp, ShieldCheck, Square, Zap } from 'lucide-react';
import { useState, type FormEvent } from 'react';

type ChatComposerProps = {
  name: string;
  streaming: boolean;
  // Ask (false): actions wait for an approval card. Auto (true): they run straight away.
  autoApprove: boolean;
  onAutoApproveChange: (autoApprove: boolean) => void;
  onSend: (text: string) => Promise<void>;
  onStop: () => void;
};

/** The message box at the bottom of the chat, with the Ask / Auto switch and Send (or Stop). */
export function ChatComposer(props: ChatComposerProps) {
  const { name, streaming, autoApprove, onAutoApproveChange, onSend, onStop } = props;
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
        <AutoApproveSwitch autoApprove={autoApprove} onChange={onAutoApproveChange} />
        <label htmlFor="message" className="sr-only">
          Message {name}
        </label>
        <input
          id="message"
          placeholder={`Message ${name}`}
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
            <ArrowUp size={17} strokeWidth={2} aria-hidden="true" />
          </button>
        )}
      </form>
    </div>
  );
}

type AutoApproveSwitchProps = { autoApprove: boolean; onChange: (autoApprove: boolean) => void };

/** Ask or Auto for this chat; a click flips it. Auto runs actions without approval cards. */
function AutoApproveSwitch({ autoApprove, onChange }: AutoApproveSwitchProps) {
  const Icon = autoApprove ? Zap : ShieldCheck;
  return (
    <button
      type="button"
      className={autoApprove ? 'chat__mode chat__mode--auto' : 'chat__mode'}
      aria-pressed={autoApprove}
      aria-label={autoApprove ? 'Auto: actions run without asking' : 'Ask: actions wait for you'}
      title={
        autoApprove
          ? 'Auto: in this chat, actions run without asking. Click to ask first again.'
          : 'Ask: actions wait for your approval. Click to let this chat act on its own.'
      }
      onClick={() => onChange(!autoApprove)}
    >
      <Icon size={14} strokeWidth={2.2} aria-hidden="true" />
      {autoApprove ? 'Auto' : 'Ask'}
    </button>
  );
}

import {useEffect, useMemo, useRef, useState, type RefObject} from 'react';
import type {Message} from './types';

function excerpt(text: string) {
  return text.slice(0, 500).replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/^#+\s+|[*`]+/gm, '').replace(/\s+/g, ' ').trim();
}

export function conversationTurns(messages: Message[]) {
  const turns: {id: string; prompt: string; answer: string}[] = [];
  for (const message of messages) {
    if (message.role === 'user') {
      turns.push({id: message.id, prompt: excerpt(message.text), answer: ''});
    } else if (message.role === 'assistant' || message.role === 'error') {
      const last = turns.at(-1);
      if (last && last.answer.length < 350) last.answer = (last.answer + ' ' + excerpt(message.text)).trim();
    }
  }
  return turns;
}

export function TurnRail({messages, scroll}: {messages: Message[]; scroll: RefObject<HTMLDivElement>}) {
  const turns = useMemo(() => conversationTurns(messages), [messages]);
  const [active, setActive] = useState(0);
  const [peek, setPeek] = useState<{index: number; top: number}>();
  const rail = useRef<HTMLElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const anchors = useRef<HTMLElement[]>([]);

  useEffect(() => {
    const box = scroll.current;
    if (!box) return;
    const rows = anchors.current = Array.from(box.querySelectorAll<HTMLElement>('.role-user'));
    const track = () => {
      const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 2;
      const line = box.getBoundingClientRect().top + Math.min(80, box.clientHeight / 5);
      let first = 0, last = rows.length - 1;
      while (!atEnd && first < last) {
        const mid = Math.ceil((first + last) / 2);
        if (rows[mid].getBoundingClientRect().top <= line) first = mid;
        else last = mid - 1;
      }
      setActive(Math.max(0, last));
    };
    track();
    const observer = new ResizeObserver(track);
    observer.observe(box);
    if (box.firstElementChild) observer.observe(box.firstElementChild);
    box.addEventListener('scroll', track, {passive: true});
    return () => { observer.disconnect(); box.removeEventListener('scroll', track); };
  }, [scroll, turns.length]);

  useEffect(() => {
    list.current?.children[active]?.scrollIntoView({block: 'nearest'});
  }, [active]);

  function preview(index: number, button: HTMLButtonElement) {
    const rect = button.getBoundingClientRect();
    setPeek({index, top: rect.top + rect.height / 2 - rail.current!.getBoundingClientRect().top});
  }

  function jump(index: number) {
    const box = scroll.current;
    const row = anchors.current[index];
    if (!box || !row) return;
    box.scrollTop += row.getBoundingClientRect().top - box.getBoundingClientRect().top - 20;
    setActive(index);
    setPeek(undefined);
  }

  if (!turns.length) return null;
  const hovered = peek && turns[peek.index];
  const center = peek?.index ?? active;
  return <nav className="turn-rail" ref={rail} aria-label="Conversation timeline" onMouseLeave={() => setPeek(undefined)}>
    <div className="turn-ticks" ref={list} onScroll={event => {
      const tick = event.currentTarget.querySelector<HTMLButtonElement>('button:hover, button:focus-visible');
      if (tick) preview(Number(tick.value), tick);
      else setPeek(undefined);
    }}>
      {turns.map(({id, prompt}, i) => <button key={id} type="button" value={i}
        aria-label={'Turn ' + (i + 1) + ': ' + prompt.slice(0, 100)}
        aria-current={active === i ? 'location' : undefined} tabIndex={i === active ? 0 : -1}
        data-distance={Math.min(3, Math.abs(i - center))}
        onMouseEnter={e => preview(i, e.currentTarget)}
        onFocus={e => preview(i, e.currentTarget)} onBlur={() => setPeek(undefined)}
        onClick={() => jump(i)} onKeyDown={e => {
          if (e.key === 'Escape') return setPeek(undefined);
          const next = e.key === 'ArrowUp' ? i - 1 : e.key === 'ArrowDown' ? i + 1 :
            e.key === 'Home' ? 0 : e.key === 'End' ? turns.length - 1 : undefined;
          if (next === undefined) return;
          e.preventDefault();
          list.current?.querySelectorAll('button')[next]?.focus();
        }}/>)}
    </div>
    {peek && hovered && <div className="turn-preview" role="tooltip" style={{top: 'clamp(65px, ' + peek.top + 'px, 100% - 65px)'}}>
      <strong>{hovered.prompt}</strong>
      {hovered.answer && <span>{hovered.answer}</span>}
    </div>}
  </nav>;
}

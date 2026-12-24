import {createContext, useContext, useEffect, useRef, useState, type KeyboardEvent, type RefObject} from 'react';
import {AudioLines, Clapperboard, Film, Image, Lock, LockOpen, Pencil, Gauge, X} from 'lucide-react';
import {request} from './api';
import type {Artifact} from './types';

type Asset = {
  asset_id: string; version: number; type: 'image' | 'video' | 'audio'; name: string; path: string; size: number; thumbnail?: string;
};
type Picked = Asset & {role: string};
type Take = {
  id: string; keys: string[]; method: string; status: string; duration?: number;
  segments?: Record<string, {file: string; start: number; end: number}>;
};
type Catalog = {
  assets: Asset[]; takes: Take[]; locked: string[]; selected: Record<string, string>; stale: boolean;
  limits: {images: number; videos: number};
  caps: {verified: boolean; reason?: string; roles?: Record<string, string[]>; edit?: boolean;
    frames?: string[]; max_counts?: Record<string, number>; max_mb?: Record<string, number>};
  mentions: {assets: Picked[]}[];
};
const empty = {images: 0, videos: 0, share: false, mentions: [] as Picked[]};
const roles = {
  image: ['identity', 'location', 'prop', 'vehicle', 'style', 'wardrobe', 'appearance', 'first_frame', 'last_frame'],
  video: ['motion', 'camera', 'timing', 'previs', 'source'],
  audio: ['voice', 'rhythm', 'sound'],
};
const url = (id: string, path: string) => '/api/artifact?session=' + encodeURIComponent(id) + '&path=' + encodeURIComponent(path);
const same = (a: Asset, b: Asset) => a.asset_id === b.asset_id && a.version === b.version;

export function useAdaptive(id: string, active: boolean, artifacts: Artifact[], busy: boolean,
  refresh: (id: string) => Promise<void>, error: (message: string) => void, revise: (text: string) => void) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [policy, setPolicy] = useState(empty);
  const [saving, setSaving] = useState(false);
  const seq = useRef(0);
  function query(action: string, args = {}) {
    return request<Catalog>('/api/adaptive', {method: 'POST', body: JSON.stringify({sessionId: id, action, ...args})});
  }
  useEffect(() => {
    setPolicy(empty);
    setCatalog(undefined);
    setSaving(false);
    return () => { seq.current++; };
  }, [id, active]);
  useEffect(() => {
    if (!active || !id || busy || saving) return;
    const n = ++seq.current;
    const timer = window.setTimeout(() => {
      void query('state').then(data => { if (seq.current === n) setCatalog(data); })
        .catch(e => { if (seq.current === n) error(e.message); });
    }, 90);
    return () => { window.clearTimeout(timer); if (n === seq.current) seq.current++; };
  }, [id, active, artifacts, busy, saving]);
  async function apply(action: string, args = {}) {
    if (saving || busy) return;
    setSaving(true);
    error('');
    const n = ++seq.current;
    try {
      const result = await query(action, args);
      if (seq.current !== n) return;
      setCatalog(result);
      await refresh(id);
    } catch (e) {
      if (seq.current === n) error((e as Error).message);
    } finally {
      if (seq.current === n) setSaving(false);
    }
  }
  const missing = policy.mentions.find(p => !catalog?.assets.some(a => same(p, a)));
  const caps = catalog?.caps;
  const conflict = policy.videos > 0 && policy.mentions.find(p => {
    if (!caps?.verified || p.role === 'auto') return false;
    if (p.role === 'source') return !caps.edit;
    if (p.role.endsWith('_frame')) return !caps.frames?.includes(p.role);
    return !caps.roles?.[p.type]?.includes(p.role) || p.size > (caps.max_mb?.[p.type] ?? Infinity) * 1048576 ||
      policy.mentions.filter(a => a.type === p.type).length > (caps.max_counts?.[p.type] ?? Infinity);
  });
  const warning = missing ? missing.name + ' changed or is missing. Select it again.' :
    conflict ? conflict.name + ': incompatible video reference. Use local composition or another model.' : '';
  return {id, catalog, policy, setPolicy, warning, missing, reset: () => setPolicy(empty), apply, busy: busy || saving, revise, saving};
}
type Editor = ReturnType<typeof useAdaptive>;
export const AdaptiveEditor = createContext<Editor | undefined>(undefined);

export function usePicker(editor: Editor, enabled: boolean, draft: string, setDraft: (v: string) => void, input: RefObject<HTMLTextAreaElement>) {
  const [caret, setCaret] = useState(-1);
  const [index, select] = useState(0);
  const [composing, compose] = useState(false);
  const {catalog, policy, setPolicy} = editor;
  const match = enabled && !composing && caret >= 0 && draft.slice(0, caret).match(/(?:^|[\s，。！？、（(\p{Script=Han}])@([^\s@]*)$/u);
  const query = match ? match[1].toLowerCase() : '';
  const names = new Map<string, number>();
  const prior = new Map<string, Picked>();
  if (match) {
    for (const a of catalog?.assets ?? []) names.set(a.name, (names.get(a.name) ?? 0) + 1);
    for (const m of catalog?.mentions ?? []) for (const a of m.assets) prior.set(a.asset_id, a);
  }
  const items = match ? (catalog?.assets ?? []).filter(a =>
    (a.name + ' ' + a.type + ' ' + a.path).toLowerCase().includes(query))
    .sort((a, b) => Number(prior.has(b.asset_id)) - Number(prior.has(a.asset_id))) : [];
  const label = (a: Asset) => (names.get(a.name) ?? 0) > 1 ? a.name + ' · ' + a.asset_id.slice(0, 5) : a.name;
  const unavailable = [...prior.values()].filter(p => !catalog?.assets.some(a => same(p, a)) && p.name.toLowerCase().includes(query));
  const current = items[index] || items[0];
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({block: 'nearest'});
  }, [index, query]);
  function choose(asset: Asset) {
    const name = label(asset);
    const prefix = draft.slice(0, caret - query.length - 1) + '@' + name + ' ';
    setDraft(prefix + draft.slice(caret));
    if (!policy.mentions.some(p => same(p, asset))) setPolicy({...policy, mentions: [...policy.mentions, {...asset, name, role: 'auto'}]});
    setCaret(-1);
    requestAnimationFrame(() => { input.current?.focus(); input.current?.setSelectionRange(prefix.length, prefix.length); });
  }
  function key(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!match || composing) return false;
    if (event.key === 'Escape') setCaret(-1);
    else if (current && ['Tab', 'Enter'].includes(event.key)) choose(current);
    else if (current && ['ArrowDown', 'ArrowUp'].includes(event.key)) {
      select((index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length);
    } else return false;
    event.preventDefault();
    return true;
  }
  const menu = match && <div className="slash-command-menu asset-picker" ref={list} role="listbox" aria-label="Project media">
    {items.length === 0 && <span className="slash-command-empty">No matching media</span>}
    {items.map(a => <button key={a.asset_id} type="button" role="option" aria-selected={current === a}
      onMouseDown={e => e.preventDefault()} onClick={() => choose(a)}>
      {a.thumbnail || (a.type === 'image' && a.size <= 2_000_000)
        ? <img loading="lazy" src={url(editor.id, a.thumbnail || a.path) + '&v=' + a.version} alt=""/>
        : a.type === 'audio' ? <AudioLines size={16}/> : a.type === 'image' ? <Image size={16}/> : <Film size={16}/>}
      <span>{label(a)}</span><small>{a.type} · v{a.version}</small>
    </button>)}
    {unavailable.map(p => <span className="slash-command-empty" key={p.asset_id}>{p.name} · v{p.version} unavailable</span>)}
  </div>;
  const tags = !!policy.mentions.length && <div className="composer-attachments">
    {policy.mentions.map(p => <span className="composer-attachment asset-tag" key={p.asset_id + ':' + p.version}>
      <span>@{p.name} · v{p.version}</span>
      <select value={p.role} aria-label={'Role of ' + p.name} onChange={e => setPolicy({...policy,
        mentions: policy.mentions.map(x => x === p ? {...p, role: e.target.value} : x)})}>
        {['auto', ...roles[p.type]].map(r => <option key={r} value={r}>{r.replace('_', ' ')}</option>)}
      </select>
      <button aria-label={'Remove ' + p.name} onClick={() => {
        setPolicy({...policy, mentions: policy.mentions.filter(x => x !== p)});
        const token = '@' + p.name;
        const at = draft.lastIndexOf(token);
        if (at >= 0) setDraft(draft.slice(0, at) + draft.slice(at + token.length));
      }}><X size={12}/></button>
    </span>)}
    {editor.warning && <small role="alert">{editor.warning}</small>}
  </div>;
  return {key, menu, tags, compose, caret: (pos: number) => { setCaret(pos); select(0); }};
}

export function MediaBudget({editor}: {editor: Editor}) {
  const {policy, catalog, setPolicy} = editor;
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    function close(e: PointerEvent) { if (!ref.current?.contains(e.target as Node)) setOpen(false); }
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, []);
  return <div ref={ref} onKeyDown={e => { if (e.key === 'Escape') setOpen(false); }}>
    <button className="media-budget" type="button" title="Paid media limits for this turn" aria-expanded={open}
      onClick={() => setOpen(!open)}><Gauge size={15}/><span>{policy.images + policy.videos ? policy.images + ' images · ' + policy.videos + ' videos' : 'Media limits'}</span></button>
    {open && <div className="budget-menu">
      <strong>Paid calls this turn</strong>
      {(['images', 'videos'] as const).map(kind => <label key={kind}>{kind}
        <input type="number" min={0} max={catalog?.limits[kind] ?? (kind === 'images' ? 4 : 2)} value={policy[kind]}
          disabled={kind === 'videos' && catalog?.caps.verified === false}
          onChange={e => setPolicy({...policy, [kind]: Math.max(0, Math.min(+e.target.max, Math.floor(+e.target.value)))})}/>
      </label>)}
      {catalog?.caps.reason && <small>{catalog.caps.reason}</small>}
      <label><input type="checkbox" checked={policy.share} onChange={e => setPolicy({...policy, share: e.target.checked})}/>Allow agent-selected project references</label>
      {!policy.share && <small>Only tagged references may be sent to media providers.</small>}
    </div>}
  </div>;
}

function Review({editor, take}: {editor: Editor; take: Take}) {
  const video = useRef<HTMLVideoElement>(null);
  const [cuts, setCuts] = useState<string[]>(() => take.keys.slice(1).map(() => ''));
  const [reviewed, setReviewed] = useState(false);
  const update = (i: number, value: string) => setCuts(cuts.map((c, n) => n === i ? value : c));
  const locked = take.keys.some(k => editor.catalog?.locked.includes(k));
  return <details className="cut-review">
    <summary>Review cuts · Shots {take.keys.map(k => Number(k.split('/').pop()) + 1).join(', ')}</summary>
    <video ref={video} controls playsInline preload="none" src={url(editor.id, 'adaptive/takes/' + take.id + '/source.mp4')}/>
    {cuts.map((cut, i) => <label key={i}>Cut {i+1} (s)
      <input type="number" min="0" max={take.duration} step=".01" value={cut} onChange={e => update(i, e.target.value)}/>
      <button onClick={() => update(i, video.current!.currentTime.toFixed(2))}>Mark here</button>
    </label>)}
    <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)}/>Shot count and order verified</label>
    <button disabled={locked || editor.busy || !reviewed || cuts.some(c => !c)}
      onClick={() => void editor.apply('confirm', {take: take.id, reviewed, cuts: cuts.map(Number)})}>
      {locked ? 'Includes a locked shot' : 'Use these cuts'}</button>
    <button disabled={editor.busy} onClick={() => void editor.apply('dismiss', {take: take.id})}>Keep original only</button>
  </details>;
}

export function PendingTakes() {
  const editor = useContext(AdaptiveEditor);
  if (!editor?.catalog) return null;
  return <>
    {editor.catalog.takes.filter(t => t.status === 'review').map(t => <Review key={t.id} editor={editor} take={t}/>)}
    {editor.catalog.takes.filter(t => ['polling', 'submitting'].includes(t.status)).map(t =>
      <details key={t.id} className="cut-review">
        <summary>Unverified job · Shots {t.keys.map(k => Number(k.split('/').pop()) + 1).join(', ')}</summary>
        {t.status === 'polling' && <button disabled={editor.busy} onClick={() => editor.revise('Resume existing video take ' + t.id + ' only. Do not submit a new job.')}>Resume job</button>}
        <button disabled={editor.busy} onClick={() => {
          if (window.confirm('Have you checked the provider? This does not cancel a billed job. Dismissing allows a new paid submission.'))
            void editor.apply('dismiss', {take: t.id});
        }}>Dismiss</button>
      </details>)}
    {editor.catalog.stale && <button className="assemble-cut" disabled={editor.busy}
      onClick={() => void editor.apply('compose')}><Clapperboard size={14}/>Assemble selected shots</button>}
  </>;
}

export function TakeControls({dir}: {dir: string}) {
  const editor = useContext(AdaptiveEditor);
  const [preview, setPreview] = useState('');
  if (!editor?.catalog || !dir.startsWith('adaptive/')) return null;
  const {catalog, apply, busy} = editor;
  const key = dir.slice('adaptive/'.length, -1);
  const locked = catalog.locked.includes(key);
  const takes = catalog.takes.filter(t => t.segments?.[key]);
  const selected = catalog.selected[key];
  const current = takes.find(t => t.id === (preview || selected));
  const segment = current?.segments?.[key];
  const pending = catalog.takes.find(t => t.keys.includes(key) && ['review', 'submitting', 'polling'].includes(t.status));
  return <div className="take-controls">
    <div>
      <span>{current?.method ?? 'Planned'}</span>
      {takes.length > 1 && <select aria-label="Preview take" value={preview || selected} onChange={e => setPreview(e.target.value)}>
        {takes.map((t, i) => <option key={t.id} value={t.id}>v{i+1}{t.id === selected ? ' · Current' : ''}</option>)}
      </select>}
      <button className="icon-button" disabled={busy || locked} title="Revise shot" aria-label="Revise shot"
        onClick={() => editor.revise('Revise only scene ' + (Number(key.split('/')[0].slice(6))+1) + ', shot ' + (Number(key.split('/').pop())+1) + ': ')}><Pencil size={14}/></button>
      <button className="icon-button" disabled={busy} aria-label={locked ? 'Unlock shot' : 'Lock shot'} title={locked ? 'Unlock shot' : 'Lock shot'}
        onClick={() => void apply('lock', {key, locked: !locked})}>{locked ? <Lock size={14}/> : <LockOpen size={14}/>}</button>
    </div>
    {pending && <small>{pending.status === 'review' ? 'Awaiting cut review' : 'Awaiting provider verification'}</small>}
    {current && current.keys.length > 1 && segment && <small>Shared source · {segment.start.toFixed(2)}–{segment.end.toFixed(2)} s</small>}
    {preview && current && segment && preview !== selected && <>
      <video controls playsInline src={url(editor.id, 'adaptive/takes/' + current.id + '/' + segment.file)}/>
      <button disabled={busy || locked} onClick={() => void apply('select', {key, take: preview})}>Use this version</button>
    </>}
  </div>;
}

import {useEffect, useRef, useState} from 'react';
import {Brain, Check, ChevronDown, Film, FolderPlus, Image, Proportions, SlidersHorizontal} from 'lucide-react';
import {getAgentConfig, saveAgentConfig} from './api';
import type {AgentConfig, ModelKind} from './types';

const fields = [
  {key: 'llm', label: 'LLM', Icon: Brain},
  {key: 'image', label: 'Image Model', Icon: Image},
  {key: 'video', label: 'Video Model', Icon: Film},
] as const;

export function ComposerModels({busy, ratio, ratioLocked, onRatio, onNewProject, experimental, onModelsChanged}: {
  onModelsChanged?: () => void;
  experimental?: boolean;
  busy: boolean; ratio: string; ratioLocked: boolean; onRatio: (value: string) => void; onNewProject: () => void;
}) {
  const [open, setOpen] = useState<'models' | 'ratio' | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const ratioTrigger = useRef<HTMLButtonElement>(null);
  const close = () => { setOpen(null); (open === 'ratio' ? ratioTrigger : trigger).current?.focus(); };
  useEffect(() => { if (busy) setOpen((current) => current === 'models' ? null : current); }, [busy]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(null);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  return <div className="composer-pickers" ref={root} onKeyDown={(event) => {
    if (open && event.key === 'Escape') { event.preventDefault(); close(); }
  }}>
    <button type="button" ref={trigger} className="composer-model-trigger" aria-expanded={open === 'models'}
      aria-controls={open === 'models' ? 'composer-model-options' : undefined} disabled={busy}
      title={busy ? 'Models can be changed between turns' : 'Choose workspace models'}
      onClick={() => setOpen(open === 'models' ? null : 'models')}>
      <SlidersHorizontal size={15} /><span>Models</span><ChevronDown size={12} />
    </button>
    {open === 'models' && !busy && <ModelOptions experimental={experimental} onSaved={(c) => {
      if (!ratioLocked && !c.aspectRatios.includes(ratio)) onRatio(c.aspectRatios[0]);
      onModelsChanged?.();
      close();
    }} />}
    <button type="button" ref={ratioTrigger} className="composer-model-trigger ratio-trigger" aria-expanded={open === 'ratio'}
      aria-controls={open === 'ratio' ? 'composer-ratio-options' : undefined} aria-label={'Generation aspect ratio: ' + ratio}
      title="Generation aspect ratio" onClick={() => setOpen(open === 'ratio' ? null : 'ratio')}>
      <Proportions size={15}/>{ratio}<ChevronDown size={12}/>
    </button>
    {open === 'ratio' && <RatioOptions ratio={ratio} busy={busy} locked={ratioLocked}
      onChoose={(value) => { onRatio(value); close(); }} onNew={() => { setOpen(null); onNewProject(); }}/>}
  </div>;
}

function RatioOptions({ratio, busy, locked, onChoose, onNew}: {
  ratio: string; busy: boolean; locked: boolean; onChoose: (value: string) => void; onNew: () => void;
}) {
  const [choices, setChoices] = useState<string[]>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    getAgentConfig().then(({aspectRatios}) => {
      if (!aspectRatios?.length) throw new Error('Missing formats');
      if (live) setChoices(aspectRatios);
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [attempt]);
  return <section className="model-options ratio-options" id="composer-ratio-options" aria-label="Aspect ratio options">
    <strong>Aspect ratio</strong>
    {failed ? <><span role="alert">Could not load aspect ratios.</span>
      <button type="button" onClick={() => { setFailed(false); setAttempt(attempt + 1); }}>Retry</button></>
      : !choices ? <span role="status">Loading formats…</span>
      : [...new Set([ratio, ...choices])].map((value) =>
        <button key={value} type="button" aria-pressed={ratio === value}
          disabled={busy || locked || !choices.includes(value)} onClick={() => onChoose(value)}>
          {value}{ratio === value && <Check size={14}/>}
        </button>)}
    {locked ? <><p>This project already has rendered media. Its aspect ratio is fixed.</p>
      {!busy && <button type="button" onClick={onNew}><FolderPlus size={14}/>New project</button>}</>
      : busy ? <p>Formats can be changed between turns.</p>
      : choices?.length === 1 && <p>Only {choices[0]} is available for this model pair.</p>}
  </section>;
}

function ModelOptions({onSaved, experimental}: {onSaved: (config: AgentConfig) => void; experimental?: boolean}) {
  const [models, setModels] = useState<AgentConfig['models']>();
  const [draft, setDraft] = useState<Partial<Record<ModelKind, string>>>({});
  const [custom, setCustom] = useState<Partial<Record<ModelKind, boolean>>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    getAgentConfig().then((c) => { if (live) setModels(c.models); })
      .catch((e) => { if (live) setError(String(e)); });
    return () => { live = false; };
  }, []);
  const changes = fields.filter(({key}) => draft[key] !== undefined && draft[key]?.trim() !== models?.[key].current);
  async function save() {
    if (!changes.length || saving) return;
    setSaving(true);
    try {
      onSaved(await saveAgentConfig({sections: Object.fromEntries(changes.map(({key}) => [key, {model: draft[key]!.trim()}]))}));
    } catch (e) { setError(String(e)); setSaving(false); }
  }
  return <form id="composer-model-options" className="model-options" aria-label="Workspace models"
    onSubmit={(event) => { event.preventDefault(); void save(); }}>
    {models ? fields.filter(f => !experimental || f.key !== 'video').map(({key, label, Icon}) => <div key={key} className="model-field">
      <label htmlFor={'model-' + key}><Icon size={15} />{label}</label>
      <select id={'model-' + key} disabled={saving || models[key].locked}
        title={models[key].locked ? 'Set by VIMAX_' + key.toUpperCase() + '_MODEL' : undefined}
        value={custom[key] ? '' : draft[key] ?? models[key].current}
        onChange={(e) => {
          setCustom({...custom, [key]: !e.target.value});
          setDraft({...draft, [key]: e.target.value});
        }}>
        {models[key].choices.map((name) => <option key={name}>{name}</option>)}
        <option value="">Custom model…</option>
      </select>
      {custom[key] && <input autoFocus aria-label={label + ' ID'} value={draft[key] ?? ''} disabled={saving}
        placeholder="Model ID" maxLength={2048} onChange={(e) => setDraft({...draft, [key]: e.target.value})} />}
    </div>) : !error && <span role="status">Loading models…</span>}
    {error && <span role="alert">{error}</span>}
    {models && <button type="submit" className="model-apply" disabled={saving || !changes.length || changes.some(({key}) => !draft[key]?.trim())}>
      {saving ? 'Saving…' : 'Apply'}
    </button>}
  </form>;
}

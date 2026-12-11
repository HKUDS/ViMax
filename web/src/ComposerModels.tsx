import {useEffect, useRef, useState} from 'react';
import {Brain, ChevronDown, Film, Image, SlidersHorizontal} from 'lucide-react';
import {getAgentConfig, saveAgentConfig} from './api';
import type {AgentConfig, ModelKind} from './types';

const fields = [
  {key: 'llm', label: 'LLM', Icon: Brain},
  {key: 'image', label: 'Image Model', Icon: Image},
  {key: 'video', label: 'Video Model', Icon: Film},
] as const;

export function ComposerModels({busy}: {busy: boolean}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = () => { setOpen(false); trigger.current?.focus(); };
  useEffect(() => { if (busy) setOpen(false); }, [busy]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  return <div ref={root} onKeyDown={(event) => {
    if (open && event.key === 'Escape') { event.preventDefault(); close(); }
  }}>
    <button type="button" ref={trigger} className="composer-model-trigger" aria-expanded={open}
      aria-controls={open ? 'composer-model-options' : undefined} disabled={busy}
      title={busy ? 'Models can be changed between turns' : 'Choose workspace models'}
      onClick={() => setOpen(!open)}>
      <SlidersHorizontal size={15} /><span>Models</span><ChevronDown size={12} />
    </button>
    {open && !busy && <ModelOptions onSaved={close} />}
  </div>;
}

function ModelOptions({onSaved}: {onSaved: () => void}) {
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
      await saveAgentConfig({sections: Object.fromEntries(changes.map(({key}) => [key, {model: draft[key]!.trim()}]))});
      onSaved();
    } catch (e) { setError(String(e)); setSaving(false); }
  }
  return <form id="composer-model-options" className="model-options" aria-label="Workspace models"
    onSubmit={(event) => { event.preventDefault(); void save(); }}>
    {models ? fields.map(({key, label, Icon}) => <div key={key} className="model-field">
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

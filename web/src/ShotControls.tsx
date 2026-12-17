import {createContext, useContext, useId, useState} from 'react';
import {Check, Pencil, RotateCw, X} from 'lucide-react';
import type {Artifact, JsonValue} from './types';
import {isJsonObject} from './artifactPresentation';

type RecordText = Record<string, string>;
type Edit = {file: string; changes: RecordText; original: RecordText};
export const ShotActions = createContext<{experimental?: boolean; busy: boolean; run: (shot: string, action: 'edit' | 'image' | 'video', details?: Edit) => Promise<void>}>({
  busy: true, run: async () => {throw new Error('No project selected.');},
});
const labels: RecordText = {
  visual_desc: 'Visual description', ff_desc: 'First frame', lf_desc: 'Last frame', motion_desc: 'Motion',
  audio_desc: 'Audio', variation_reason: 'Variation notes', text_prompt: 'Image prompt',
};
export function RegenerateButton({shot, kind, exists, available}: {shot: string; kind: 'image' | 'video'; exists: boolean; available: boolean}) {
  const {busy, run, experimental} = useContext(ShotActions);
  const [pending, setPending] = useState(false), [error, setError] = useState('');
  if (experimental || shot.startsWith('experimental/')) return null;
  const label = (exists ? 'Regenerate ' : 'Generate ') + (kind === 'image' ? 'keyframe' : 'clip');
  return <><button type="button" className="retake-button" aria-label={label} disabled={!available || busy || pending}
    title={!available ? 'Waiting for shot inputs' : label} onClick={async () => {
      setError(''); setPending(true);
      try { await run(shot, kind); } catch (err) { setError(err instanceof Error ? err.message : 'Generation failed.'); }
      finally {setPending(false);}
    }}><RotateCw size={14}/><span>{exists ? 'Regenerate' : 'Generate'}</span></button>
    {error && <small role="alert" className="shot-error">{error}</small>}</>;
}

export function ShotEditor({file, value}: {file: Artifact; value: JsonValue}) {
  const {busy, run, experimental} = useContext(ShotActions);
  const id = useId();
  const [draft, setDraft] = useState<RecordText>(), [original, setOriginal] = useState<RecordText>({});
  const [saving, setSaving] = useState(false), [error, setError] = useState('');
  const match = file.path.match(/^(.*\/shots\/\d+)\/(shot_description|(?:first|last)_frame_selector_output)\.json$/);
  if (experimental || file.path.startsWith('experimental/') || !match || !isJsonObject(value)) return null;
  const fields = Object.fromEntries(Object.entries(value).filter(([k,v]) => typeof v === 'string' &&
    Object.hasOwn(labels, k) && (match[2] === 'shot_description' ? k !== 'text_prompt' : k === 'text_prompt'))) as RecordText;
  if (!Object.keys(fields).length) return null;
  if (!draft) return <button className="shot-edit-button" disabled={busy} onClick={() => {
    setOriginal(fields); setDraft(fields); setError('');
  }}><Pencil size={13}/>Edit</button>;
  const changes = Object.fromEntries(Object.entries(draft).filter(([k,v]) => v !== original[k]));
  return <form className="shot-editor" onSubmit={async e => {
    e.preventDefault(); setSaving(true); setError('');
    try {await run(match[1], 'edit', {file: file.name, original, changes}); setDraft(undefined);}
    catch (err) {setError(err instanceof Error ? err.message : 'Could not save.');}
    finally {setSaving(false);}
  }}>{Object.entries(draft).map(([k,v]) => <div className="shot-edit-field" key={k}><label htmlFor={id + k}>{labels[k]}</label>
    <textarea id={id + k} value={v} maxLength={24000} required disabled={saving} rows={3}
      onChange={e => setDraft({...draft, [k]: e.target.value})}/></div>)}
    <div><button className="shot-edit-button" disabled={saving || busy || !Object.keys(changes).length}><Check size={14}/>Save</button>
    <button className="shot-edit-button" type="button" disabled={saving} onClick={() => setDraft(undefined)}><X size={14}/>Cancel</button></div>
    {error && <small role="alert" className="shot-error">{error}</small>}
  </form>;
}

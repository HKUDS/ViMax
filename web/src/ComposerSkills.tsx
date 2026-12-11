import {useEffect, useRef, useState} from 'react';
import {ChevronDown} from 'lucide-react';
import {getSkills, setSkillsEnabled, type SkillInfo} from './api';

export function ComposerSkills({busy}: {busy: boolean}) {
  const [open, setOpen] = useState(false), [enabled, setEnabled] = useState(false);
  const [entries, setEntries] = useState<SkillInfo[]>(), [error, setError] = useState('');
  const [saving, setSaving] = useState(false), [retry, setRetry] = useState(0);
  const root = useRef<HTMLDivElement>(null), toggle = useRef<HTMLButtonElement>(null);
  const version = useRef(0);
  useEffect(() => {
    let live = true;
    const refresh = () => {
      const seq = ++version.current;
      getSkills(open).then(s => {
        if (!live) return;
        if (seq === version.current) setEnabled(s.enabled);
        if (open) setEntries(s.skills ?? []);
        setError('');
      }).catch(() => { if (live) setError('Could not load workspace skills.'); });
    };
    refresh(); window.addEventListener('focus', refresh);
    return () => { live = false; window.removeEventListener('focus', refresh); };
  }, [open, retry]);
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [open]);
  async function change() {
    setSaving(true); setError(''); setOpen(true);
    try { const s = await setSkillsEnabled(!enabled); ++version.current; setEnabled(s.enabled); }
    catch {setError('Could not update the workspace setting.');}
    finally {setSaving(false);}
  }
  return <div className="composer-skills" ref={root} onKeyDown={e => {
    if (open && e.key === 'Escape') {setOpen(false); toggle.current?.focus();}
  }}>
    <button type="button" ref={toggle} className="composer-model-trigger skills-toggle" role="switch"
      aria-label="Prompt skills" aria-checked={enabled} title="Enable prompt skills for workspace chats" disabled={saving || busy}
      onClick={() => void change()}><i aria-hidden="true"/><span>Skills</span></button>
    <button className="composer-model-trigger skills-browse" title="Browse prompt skills" aria-label="Browse prompt skills"
      aria-expanded={open} onClick={() => setOpen(!open)}><ChevronDown size={13}/></button>
    {open && <section className="model-options skill-options" aria-label="Workspace skills">
      <header><strong>Prompt skills</strong><small>{enabled ? 'On' : 'Off'}</small></header>
      {error ? <div role="alert">{error} <button onClick={() => setRetry(n=>n+1)}>Retry</button></div> :
        !entries ? <span role="status">Loading skills…</span> : !entries.length ? <p>No skills installed</p> :
        entries.map(s => <article key={s.name}><strong>{s.name}</strong><small>{s.source}</small><p>{s.description}</p></article>)}
    </section>}
  </div>;
}

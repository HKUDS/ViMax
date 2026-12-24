import {lazy, Suspense, useEffect, useMemo, useRef, useState} from 'react';
import ReactMarkdown from 'react-markdown';
import {ChevronRight, FileCode2, FileText, Film, FolderOpen, GalleryHorizontalEnd, GitFork, Image as ImageIcon, Maximize2, Minimize2, Play, X} from 'lucide-react';
import {castGroups, castMembers} from './characters';
import {sceneLabel} from './shotDependencies';
import {mediaUrl, useArtifactDocuments} from './useArtifactDocuments';
import {ResizablePanel} from './ResizablePanel';
import {RegenerateButton, ShotEditor} from './ShotControls';
import {PendingTakes, TakeControls} from './Adaptive';
import {narrativeLabel, narrativeSections} from './narrative';
import {BookOpen} from 'lucide-react';
import {extractStoryboardPreviews, formatStructuredValue, friendlyArtifactTitle, friendlyFieldLabel,
  isArtifactPathField, isJsonArtifact, isJsonObject, isJsonPrimitive, isStoryboardArtifact,
  relatedVisualArtifacts, structuredRecordTitle} from './artifactPresentation';
import type {Artifact, JsonValue} from './types';

type Preview = (artifact: Artifact) => void;
const sourceFile = /\.(py|cpp|h|glsl|sh|svg)$/i;
const ShotGraph = lazy(() => import('./ShotGraph'));

export function ProjectArtifactsPanel({open, artifacts, generating, onClose, experimental, adaptive}: {
  adaptive?: boolean;
  experimental?: boolean;
  open: boolean; artifacts: Artifact[]; generating: string[]; onClose: () => void;
}) {
  const [tab, setPreferred] = useState<'story' | 'storyboard' | 'files' | 'graph'>(experimental ? 'storyboard' : 'story');
  const [preview, setPreview] = useState<Artifact>();
  const allFiles = useMemo(() => artifacts.filter((a) => a.name.toLowerCase() !== 'render_status.json')
    .sort((a, b) => a.path.localeCompare(b.path, undefined, {numeric: true})), [artifacts]);
  // Reuse a regular plan as a starting point, but never interleave two cuts of the same scene.
  const files = useMemo(() => {
    const own = allFiles.filter(f => f.path.startsWith(adaptive ? 'adaptive/' : 'experimental/'));
    if (experimental && own.some(f => isStoryboardArtifact(f) || narrativeLabel(f) || f.name === 'characters.json')) return own;
    return allFiles.filter(f => !/^(adaptive|experimental)\//.test(f.path));
  }, [allFiles, experimental, adaptive]);
  const boards = files.filter(isStoryboardArtifact);
  const cast = useMemo(() => castGroups(files), [files]);
  const {docs, errors, retry, loading} = useArtifactDocuments(!open || tab === 'files' || tab === 'story' ? [] : tab === 'graph'
    ? files.filter(f => isStoryboardArtifact(f) || /\/(camera_tree|first_frame_selector_output|last_frame_selector_output)\.json$/.test(f.path)) : boards);
  const scenes = useMemo(() => files.filter(isStoryboardArtifact).map(board => ({
    board, shots: extractStoryboardPreviews(docs?.[board.path] ?? null, board.path).map(shot => {
      const dir = board.path.slice(0, -board.name.length) + 'shots/' + shot.shotIndex + '/';
      const items = files.filter(f => f.path.startsWith(dir));
      const still = items.find(f => f.path === dir + 'first_frame.png' && f.size > 0) ||
        items.find(f => f.kind === 'image' && /^first_frame\./i.test(f.name) && f.path === dir + f.name && f.size > 0) ||
        items.find(f => /^(adaptive|experimental)\//.test(f.path) && f.path === dir + 'preview.png' && f.size > 0);
      const clips = items.filter(f => f.kind === 'video' && /^video\./i.test(f.name) && f.path === dir + f.name && f.size > 0);
      return {...shot, dir, still, clips, rest: items.filter(f => f !== still && !clips.includes(f) &&
        !(/^(adaptive|experimental)\//.test(f.path) && /^(preview\.png|first_frame_selector_output\.json)$/.test(f.name)))};
    }),
  })), [files, docs]);
  const [highlighted, highlight] = useState('');
  const highlightTimer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => () => clearTimeout(highlightTimer.current), []);
  function jump(id: string) {
    const target = document.getElementById('shot:' + id);
    if (!target) return;
    clearTimeout(highlightTimer.current);
    highlight(id);
    target.focus({preventScroll: true});
    target.scrollIntoView({block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
    highlightTimer.current = setTimeout(() => highlight(''), 2400);
  }
  const [expanded, setExpanded] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (!open) setExpanded(false); }, [open]);
  useEffect(() => {
    if (!expanded || preview) return;
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setExpanded(false); toggle.current?.focus(); }
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [expanded, preview]);
  return <ResizablePanel side="storyboard" showGrip={open && !expanded} className={'storyboard-panel project-library' + (open ? ' is-open' : '') + (open && expanded ? ' is-expanded' : '')}>
    {open && <>
      <header><strong>Artifacts</strong><div className="library-actions">
        <button type="button" ref={toggle} className="icon-button" aria-pressed={expanded}
          aria-label={expanded ? 'Restore sidebar' : 'Expand artifacts'} title={expanded ? 'Restore sidebar' : 'Expand artifacts'}
          onClick={() => setExpanded(!expanded)}>{expanded ? <Minimize2 size={16}/> : <Maximize2 size={16}/>}</button>
        <button className="icon-button" onClick={onClose} aria-label="Close artifacts"><X size={17}/></button>
      </div></header>
      <div className="library-switch" role="group" aria-label="Artifact view">
        <button aria-pressed={tab === 'story'} onClick={() => setPreferred('story')}><BookOpen size={15}/>Story</button>
        <button aria-pressed={tab === 'storyboard'} onClick={() => setPreferred('storyboard')}><GalleryHorizontalEnd size={15}/>Storyboard</button>
        <button aria-pressed={tab === 'files'} onClick={() => setPreferred('files')}><FolderOpen size={15}/>Files</button>
        {!experimental && <button aria-pressed={tab === 'graph'} onClick={() => setPreferred('graph')}><GitFork size={15}/>Shot Graph</button>}
      </div>
      {errors.length > 0 && (tab === 'graph' || tab === 'storyboard') && <div className="graph-summary" role="alert">Some files could not be read. <button onClick={retry}>Retry</button></div>}
      {tab === 'graph' ? <Suspense fallback={<p className="library-note">Loading graph…</p>}>
        <ShotGraph files={files} docs={docs} loading={loading}/>
      </Suspense> : <div className="library-scroll" key={tab}>
        {tab === 'story' ? <StoryLibrary files={files} experimental={experimental}/> : tab === 'storyboard' ? <>
          {adaptive && <PendingTakes/>}
          {scenes.some(s => s.shots.length) && <nav className="contact-sheet" aria-label="Storyboard overview">
            <h2>Storyboard overview</h2><div className="contact-tiles">
              {scenes.flatMap(({board, shots}) => shots.map(shot => {
                const scene = sceneLabel(board.path), number = String(shot.shotIndex + 1).padStart(2, '0');
                const label = scene + ' · Shot ' + number;
                return <button key={shot.id} type="button" className="contact-tile" onClick={() => jump(shot.id)}
                  title={label + ': ' + shot.description} aria-label={'Go to ' + label} aria-controls={'shot:' + shot.id}>
                  {shot.still ? <img src={mediaUrl(shot.still, true)} alt="" loading="lazy"/> : <ImageIcon size={14}/>}
                  <small>{scene.replace('Event ', 'E').replace('Scene ', 'S')} · {number}</small>
                </button>;
              }))}
            </div>
          </nav>}
          {cast.length > 0 && <section className="library-cast">{!files.some(f => /^(adaptive|experimental)\/characters\.json$/.test(f.path)) && <h2>Characters</h2>}
            {cast.map(group => group.document
              ? <CharacterFile key={group.scope} file={group.document} portraits={group.portraits} onPreview={setPreview}/>
              : <Portraits key={group.scope} images={group.portraits} onPreview={setPreview}/>)}
          </section>}
          {scenes.filter(({shots}) => !experimental || loading || shots.length).map(({board, shots}) => <section className="library-scene" key={board.url}>
            <h2>{sceneName(board)}</h2>
            {shots.length ? <ShotList shots={shots} generating={generating} highlighted={highlighted} onPreview={setPreview}/> :
              <p className="library-note">{loading ? 'Loading storyboard…' : 'No shot descriptions yet'}</p>}
          </section>)}
          {(!boards.length || (experimental && !loading && !scenes.some(s => s.shots.length))) &&
            <div className="library-empty"><GalleryHorizontalEnd size={22}/>No storyboard yet</div>}
        </> :
          <FileLibrary files={allFiles} onPreview={setPreview}/>}
      </div>}
      {preview && <MediaPreviewDialog artifact={preview} onClose={() => setPreview(undefined)} />}
    </>}
  </ResizablePanel>;
}

function sceneName(file: Artifact) {
  return sceneLabel(file.path);
}

function StoryLibrary({files, experimental}: {files: Artifact[]; experimental?: boolean}) {
  const rank = (name: string) => ({
    Story: 0, Screenplay: 1, Synopsis: 2, Novel: 3,
    'Code to Video screenplay': experimental ? -2 : 4, 'Code to Video story': experimental ? -1 : 5,
    'First draft': 6, 'Revision notes': 7,
  }[name] ?? 8);
  const narrative = files.flatMap(file => {
    const label = narrativeLabel(file); return label ? [{file, label}] : [];
  }).sort((a,b) => rank(a.label) - rank(b.label));
  return narrative.length ? <div className="story-reader">{narrative.map(({file, label}, index) =>
    <StorySection key={file.url} file={file} label={label} initial={index === 0}/>)}</div> :
    <div className="library-empty"><BookOpen size={22}/>No story or script yet</div>;
}

function StorySection({file, label, initial}: {file: Artifact; label: string; initial: boolean}) {
  const [open, setOpen] = useState(initial);
  return <details open={open} className="library-document" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary><BookOpen size={15}/><span>{label}</span><ChevronRight size={14}/></summary>
    {open && <StoryText file={file}/>}</details>;
}

function StoryText({file}: {file: Artifact}) {
  const doc = useDocument(file);
  if (!doc || doc.error) return <p className="library-note">{doc?.error || 'Loading…'}</p>;
  if (file.name.endsWith('.md') && typeof doc.value === 'string') {
    return <section><ReactMarkdown disallowedElements={['img', 'a']} unwrapDisallowed>{doc.value}</ReactMarkdown></section>;
  }
  const sections = narrativeSections(doc.value ?? null);
  return <>{sections.length ? sections.map((s, i) => <section key={i}>{s.heading && <h3>{s.heading}</h3>}<p>{s.text}</p></section>)
    : <p className="library-note">No narrative text yet</p>}</>;
}

function useDocument(file: Artifact) {
  const url = mediaUrl(file);
  const json = isJsonArtifact(file);
  const [state, setState] = useState<{value?: JsonValue; error?: string; url: string}>();
  useEffect(() => {
    const controller = new AbortController();
    fetch(url, {signal: controller.signal}).then(async (reply) => {
      if (!reply.ok) throw new Error('Could not load this file.');
      return json ? await reply.json() as JsonValue : await reply.text();
    }).then((value) => { if (!controller.signal.aborted) setState({url, value}); })
      .catch(() => { if (!controller.signal.aborted) setState({url, error: 'Could not load this file.'}); });
    return () => controller.abort();
  }, [url, json]);
  return state?.url === url ? state : undefined;
}

function Portraits({images, onPreview}: {images: Artifact[]; onPreview: Preview}) {
  if (!images.length) return null;
  return <div className="cast-portraits"><MediaGrid items={images} onPreview={onPreview}/></div>;
}

function CharacterFile({file, portraits, onPreview}: {file: Artifact; portraits: Artifact[]; onPreview: Preview}) {
  const doc = useDocument(file);
  const members = castMembers(doc?.value ?? null, portraits);
  const used = new Set(members.flatMap(c => c.images));
  return <>
    {/^(adaptive|experimental)\/characters\.json$/.test(file.path) && (members.length > 0 || portraits.length > 0) && <h2>Characters</h2>}
    {members.map((c, i) => <article key={i} className="cast-member">
      <div className="cast-copy"><h3>{c.name}</h3>{c.notes.map((note, j) => <p key={j}>{note}</p>)}</div>
      <Portraits images={c.images} onPreview={onPreview}/>
    </article>)}
    {doc?.error && <p className="library-note">{doc.error}</p>}
    <Portraits images={portraits.filter(f => !used.has(f))} onPreview={onPreview}/>
  </>;
}

function Placeholder({video, active}: {video?: boolean; active: boolean}) {
  return <span className="shot-placeholder">{active ? <>
    <span className="thinking-mark" aria-hidden="true"><i/><i/><i/></span>
    {video ? 'Generating video' : 'Generating keyframe'}
  </> : video ? <><Film size={16} aria-hidden="true"/>No video yet</> : <><ImageIcon size={16} aria-hidden="true"/>No keyframe yet</>}</span>;
}

type Shot = ReturnType<typeof extractStoryboardPreviews>[number] & {dir: string; still?: Artifact; clips: Artifact[]; rest: Artifact[]};
function ShotList({shots, generating, highlighted, onPreview}: {shots: Shot[]; generating: string[]; highlighted: string; onPreview: Preview}) {
  return <ol className="library-shots">{shots.map((shot) => {
    const {dir, still, clips, rest} = shot;
    const makingFrame = generating.includes(dir + 'first_frame.png');
    const makingClip = generating.includes(dir + 'video.mp4');
    return <li key={shot.id} id={'shot:' + shot.id} tabIndex={-1} className={highlighted === shot.id ? 'shot-highlight' : undefined}>
      <h3>Shot {String(shot.shotIndex + 1).padStart(2, '0')}</h3>
      <div className="shot-previews">
        <div>{still && !makingFrame ? <MediaTile item={still} onPreview={onPreview}/> : <Placeholder active={makingFrame}/>}
          <div className="media-caption"><span>{still?.name === 'preview.png' ? 'Preview' : 'Keyframe'}</span><RegenerateButton shot={dir.slice(0,-1)} kind="image"
            exists={!!still} available={rest.some(f => f.name === 'shot_description.json') && (!!still || rest.some(f => f.name === 'first_frame_selector_output.json'))}/></div></div>
        <div>
        {!clips.length || makingClip ? <Placeholder video active={makingClip}/> :
          <MediaTile item={clips.find(c => c.name === 'video.mp4') || clips[0]} onPreview={onPreview}/>}
          <div className="media-caption"><span>Video</span><RegenerateButton shot={dir.slice(0,-1)} kind="video"
            exists={clips.length > 0} available={!!still && rest.some(f => f.name === 'shot_description.json')}/></div></div>
      </div>
      <p>{shot.description}</p>
      <TakeControls dir={dir}/>
      {rest.length > 0 && <div className="shot-files">
        {rest.filter(f => f.kind === 'document').map(file => <FileItem key={file.url} file={file} compact onPreview={onPreview}/>)}
        <MediaGrid items={rest.filter(f => f.kind !== 'document')} onPreview={onPreview}/>
      </div>}
    </li>;
  })}</ol>;
}

function FileLibrary({files, onPreview}: {files: Artifact[]; onPreview: Preview}) {
  const groups = new Map<string, Artifact[]>();
  for (const file of files) {
    const match = file.path.match(/^(.*?scene_\d+)\//i);
    const id = file.path.match(/^(adaptive|experimental)\//)?.[1] || match?.[1] || '';
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(file);
  }
  if (!files.length) return <div className="library-empty"><FolderOpen size={22}/>No files yet</div>;
  const media = files.filter((a) => a.kind !== 'document');
  return <>{[...groups].sort(([a], [b]) => a === 'experimental' ? -1 : b === 'experimental' ? 1 : a.localeCompare(b, undefined, {numeric: true})).map(([group, entries]) =>
    <section key={group} className="library-file-group">
      <h3 className="library-section-label">{group === 'adaptive' ? 'Adaptive Mode' : group === 'experimental' ? 'Code to Video' : group ? sceneName(entries[0]) : 'Project files'}</h3>
      {entries.filter(f => /^(adaptive|experimental)\/final_video\.mp4$/.test(f.path)).map(f =>
        <video key={f.url} className="experimental-film" controls playsInline preload="none" poster={f.previewUrl && mediaUrl(f, true)} src={mediaUrl(f)} aria-label={group === 'adaptive' ? 'Adaptive film' : 'Code to Video film'}/>)}
      {entries.filter(f => f.kind === 'document').map((file) => <FileItem key={file.url} file={file} media={media} onPreview={onPreview}/>)}
      <MediaGrid items={entries.filter(f => f.kind !== 'document' && !/^(adaptive|experimental)\/final_video\.mp4$/.test(f.path))} onPreview={onPreview}/>
    </section>)}</>;
}

function MediaTile({item, onPreview}: {item: Artifact; onPreview: Preview}) {
  const video = item.kind === 'video';
  const label = (video ? 'Play ' : 'Preview ') + visualArtifactLabel(item);
  return <button type="button" className={'shot-still' + (video ? ' shot-clip' : '')} aria-label={label} title={label} onClick={() => onPreview(item)}>
    {video && !item.previewUrl
      ? <video src={mediaUrl(item)} muted playsInline preload={/^(adaptive|experimental)\//.test(item.path) ? 'none' : 'metadata'} aria-hidden="true"/>
      : <img alt="" loading="lazy" src={mediaUrl(item, true)}/>}
    {video && <Play size={16}/>}
  </button>;
}

function MediaGrid({items, onPreview}: {items: Artifact[]; onPreview: Preview}) {
  if (!items.length) return null;
  return <div className="library-media-grid">{items.map(item => <figure key={item.url}><MediaTile item={item} onPreview={onPreview}/>
    <figcaption>{visualArtifactLabel(item)}</figcaption></figure>)}</div>;
}

function FileItem({file, onPreview, media, compact}: {file: Artifact; onPreview: Preview; media?: Artifact[]; compact?: boolean}) {
  const [expanded, setExpanded] = useState(false);
  const related = media && expanded ? relatedVisualArtifacts(file, media) : [];
  const source = sourceFile.test(file.name);
  return <details className="library-document" onToggle={(event) => setExpanded(event.currentTarget.open)}>
    <summary>{source ? <FileCode2 size={15}/> : <FileText size={15}/>}
      <span>{source ? file.name : compact ? friendlyArtifactTitle(file).split(' · ').at(-1) : friendlyArtifactTitle(file)}</span><ChevronRight size={14}/></summary>
    {expanded && <div className="library-document-body"><DocumentBody file={file}/>
      <MediaGrid items={related} onPreview={onPreview}/>
    </div>}
  </details>;
}

function DocumentBody({file}: {file: Artifact}) {
  const doc = useDocument(file);
  if (!doc || doc.error) return <p className="library-note">{doc?.error || 'Loading…'}</p>;
  if (sourceFile.test(file.name)) return <pre className="library-text">{String(doc.value ?? '')}</pre>;
  if (!isJsonArtifact(file)) return <p className="library-text">{String(doc.value ?? '')}</p>;
  return <><ShotEditor file={file} value={doc.value ?? null}/><StructuredDocument artifact={file} value={doc.value ?? null}/></>;
}

function MediaPreviewDialog({artifact, onClose}: {artifact: Artifact; onClose: () => void}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} className="library-lightbox" aria-label={visualArtifactLabel(artifact)}
    onCancel={onClose} onClick={(e) => { if (e.target === ref.current) onClose(); }}>
    <header><strong>{visualArtifactLabel(artifact)}</strong>
      <button className="icon-button" aria-label="Close preview" onClick={onClose}><X size={18}/></button>
    </header>
    {artifact.kind === 'image' ? <img src={mediaUrl(artifact)} alt={visualArtifactLabel(artifact)}/> :
      <video src={mediaUrl(artifact)} controls autoPlay playsInline/>}
  </dialog>;
}

function StructuredDocument({value, artifact}: {value: JsonValue; artifact: Artifact}) {
  if (Array.isArray(value)) {
    if (value.length === 0) return <div className="structured-empty">This document is empty</div>;
    if (value.every(isJsonPrimitive)) return <StructuredField label="Contents" value={formatStructuredValue(value)} />;
    return (
      <div className="structured-records">
        {value.map((record, index) => (
          <StructuredRecord key={index} title={structuredRecordTitle(record, index, artifact)} value={record} depth={0} />
        ))}
      </div>
    );
  }
  if (isJsonObject(value)) return <StructuredRecord title="Overview" value={value} depth={0} />;
  return <StructuredField label="Contents" value={formatStructuredValue(value)} />;
}

function StructuredRecord({title, value, depth}: {title: string; value: JsonValue; depth: number}) {
  if (!isJsonObject(value)) return <StructuredField label={title} value={formatStructuredValue(value)} />;
  const entries = Object.entries(value).filter(([key]) => !isArtifactPathField(key));
  const fields = entries.filter(([, entryValue]) => isJsonPrimitive(entryValue) || isPrimitiveArray(entryValue));
  const nested = entries.filter(([, entryValue]) => !isJsonPrimitive(entryValue) && !isPrimitiveArray(entryValue));
  return (
    <section className={`structured-record depth-${Math.min(depth, 3)}`}>
      <header><h3>{title}</h3></header>
      {fields.length > 0 && (
        <div className="structured-fields">
          {fields.map(([key, entryValue]) => (
            <StructuredField key={key} label={friendlyFieldLabel(key)} value={formatStructuredValue(entryValue, key)} />
          ))}
        </div>
      )}
      {nested.map(([key, entryValue]) => (
        <StructuredNested key={key} label={friendlyFieldLabel(key)} value={entryValue} depth={depth + 1} />
      ))}
    </section>
  );
}

function StructuredNested({label, value, depth}: {label: string; value: JsonValue; depth: number}) {
  if (depth > 5) return <StructuredField label={label} value="Additional structured details" />;
  if (Array.isArray(value)) {
    if (value.length === 0) return <StructuredField label={label} value="None" />;
    return (
      <section className="structured-nested">
        <h4>{label}</h4>
        {value.map((item, index) => <StructuredRecord key={index} title={`${label} ${index + 1}`} value={item} depth={depth} />)}
      </section>
    );
  }
  return <StructuredRecord title={label} value={value} depth={depth} />;
}

function StructuredField({label, value}: {label: string; value: string}) {
  return (
    <div className={`structured-field ${value.length > 100 ? 'is-long' : ''}`}>
      <span>{label}</span>
      <p>{value}</p>
    </div>
  );
}


function isPrimitiveArray(value: JsonValue): value is Array<string | number | boolean | null> {
  return Array.isArray(value) && value.every(isJsonPrimitive);
}


function visualArtifactLabel(artifact: Artifact): string {
  const scene = artifact.path.match(/(?:^|\/)scene_(\d+)(?:\/|$)/i)?.[1];
  const shot = artifact.path.match(/(?:^|\/)shots\/(\d+)(?:\/|$)/i)?.[1];
  const portrait = artifact.path.match(/(?:^|\/)character_portraits\/([^/]+)\/([^/]+)$/i);
  const base = artifact.name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (character) => character.toUpperCase());
  if (portrait && /^(adaptive|experimental)\//.test(artifact.path)) return base;
  if (portrait) return `${portrait[1].replace(/^\d+_/, '')} · ${base}`;
  const context = [];
  if (scene !== undefined) context.push(`Scene ${Number(scene) + 1}`);
  if (shot !== undefined) context.push(`Shot ${Number(shot) + 1}`);
  return context.length > 0 ? `${context.join(' · ')} · ${base}` : base;
}

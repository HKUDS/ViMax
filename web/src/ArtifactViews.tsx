import {useEffect, useMemo, useRef, useState} from 'react';
import {ChevronRight, FileText, Film, FolderOpen, GalleryHorizontalEnd, Image as ImageIcon, Play, X} from 'lucide-react';
import {ResizablePanel} from './ResizablePanel';
import {extractStoryboardPreviews, formatStructuredValue, friendlyArtifactTitle, friendlyFieldLabel,
  isArtifactPathField, isJsonArtifact, isJsonObject, isJsonPrimitive, isStoryboardArtifact,
  relatedVisualArtifacts, structuredRecordTitle} from './artifactPresentation';
import type {Artifact, JsonValue} from './types';

type Preview = (artifact: Artifact) => void;

export function ProjectArtifactsPanel({open, artifacts, onClose}: {
  open: boolean; artifacts: Artifact[]; onClose: () => void;
}) {
  const [preferred, setPreferred] = useState<'storyboard' | 'files'>();
  const [preview, setPreview] = useState<Artifact>();
  const files = useMemo(() => artifacts.filter((a) => a.name.toLowerCase() !== 'render_status.json')
    .sort((a, b) => a.path.localeCompare(b.path, undefined, {numeric: true})), [artifacts]);
  const boards = files.filter(isStoryboardArtifact);
  const tab = preferred ?? (boards.length || !files.length ? 'storyboard' : 'files');
  const [scene, setScene] = useState('');
  const board = boards.find((a) => a.path === scene) ?? boards[0];
  return <ResizablePanel side="storyboard" showGrip={open} className={'storyboard-panel project-library' + (open ? ' is-open' : '')}>
    {open && <>
      <header><strong>Artifacts</strong><button className="icon-button" onClick={onClose} aria-label="Close artifacts"><X size={17}/></button></header>
      <div className="library-switch" role="group" aria-label="Artifact view">
        <button aria-pressed={tab === 'storyboard'} onClick={() => setPreferred('storyboard')}><GalleryHorizontalEnd size={15}/>Storyboard</button>
        <button aria-pressed={tab === 'files'} onClick={() => setPreferred('files')}><FolderOpen size={15}/>Files</button>
      </div>
      <div className="library-scroll" key={tab}>
        {tab === 'storyboard' ? board ? <>
          <div className="library-section-label">{boards.length === 1 ? sceneName(board) :
            <select aria-label="Storyboard scene" value={board.path} onChange={(e) => setScene(e.target.value)}>
              {boards.map((b) => <option key={b.path} value={b.path}>{sceneName(b)} · {b.path.split('/')[0]}</option>)}
            </select>}</div>
          <ShotList key={board.url} board={board} files={files} onPreview={setPreview}/>
        </> : <div className="library-empty"><GalleryHorizontalEnd size={22}/>No storyboard yet</div> :
          <FileLibrary files={files} onPreview={setPreview}/>}
      </div>
      {preview && <MediaPreviewDialog artifact={preview} onClose={() => setPreview(undefined)} />}
    </>}
  </ResizablePanel>;
}

function sceneName(file: Artifact) {
  const match = file.path.match(/(?:^|\/)scene_(\d+)(?:\/|$)/i);
  return match ? 'Scene ' + (Number(match[1]) + 1) : 'Scene 1';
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

function ShotList({board, files, onPreview}: {board: Artifact; files: Artifact[]; onPreview: Preview}) {
  const doc = useDocument(board);
  if (!doc || doc.error) return <p className="library-note">{doc?.error || 'Loading storyboard…'}</p>;
  const shots = extractStoryboardPreviews(doc.value ?? null, board.path);
  if (!shots.length) return <p className="library-note">No shot descriptions yet</p>;
  const prefix = board.path.slice(0, -board.name.length) + 'shots/';
  return <ol className="library-shots">{shots.map((shot) => {
    const items = files.filter((file) => file.path.startsWith(prefix + shot.shotIndex + '/'));
    const still = items.find((a) => a.name === 'first_frame.png') || items.find((a) => a.kind === 'image');
    const clips = items.filter((a) => a.kind === 'video');
    const rest = items.filter((a) => a !== still && a.kind !== 'video');
    return <li key={shot.id}>
      <h3>Shot {String(shot.shotIndex + 1).padStart(2, '0')}</h3>
      <div className="shot-previews">
        {still ? <button className="shot-still" onClick={() => onPreview(still)} aria-label={'Preview ' + visualArtifactLabel(still)}>
          <img src={mediaUrl(still)} loading="lazy" alt={'Keyframe for shot ' + (shot.shotIndex + 1)}/>
        </button> : <span className="shot-placeholder"><ImageIcon size={16} aria-hidden="true"/>No keyframe yet</span>}
        {clips.length === 0 ? <span className="shot-placeholder"><Film size={16} aria-hidden="true"/>No video yet</span> :
          clips.map((clip) => <button key={clip.url} className="shot-still shot-clip" onClick={() => onPreview(clip)}
          aria-label={'Play ' + visualArtifactLabel(clip)} title={'Play ' + visualArtifactLabel(clip)}>
          <video src={mediaUrl(clip)} muted playsInline preload="metadata" aria-hidden="true"/><Play size={16}/>
        </button>)}
      </div>
      <p>{shot.description}</p>
      {rest.length > 0 && <details className="shot-assets"><summary><ChevronRight size={14}/>Shot files <small>{rest.length}</small></summary>
        {rest.map((file) => <FileItem key={file.url} file={file} onPreview={onPreview}/>)}
      </details>}
    </li>;
  })}</ol>;
}

function FileLibrary({files, onPreview}: {files: Artifact[]; onPreview: Preview}) {
  const groups = new Map<string, Artifact[]>();
  for (const file of files) {
    const match = file.path.match(/^(.*?scene_\d+)\//i);
    const id = match?.[1] || '';
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(file);
  }
  if (!files.length) return <div className="library-empty"><FolderOpen size={22}/>No files yet</div>;
  const media = files.filter((a) => a.kind !== 'document');
  return <>{[...groups].sort(([a], [b]) => a.localeCompare(b, undefined, {numeric: true})).map(([group, entries]) =>
    <section key={group} className="library-file-group">
      <h3 className="library-section-label">{group ? sceneName(entries[0]) : 'Project files'}</h3>
      {entries.map((file) => <FileItem key={file.url} file={file} media={media} onPreview={onPreview}/>)}
    </section>)}</>;
}

function FileItem({file, onPreview, media}: {file: Artifact; onPreview: Preview; media?: Artifact[]}) {
  const [expanded, setExpanded] = useState(false);
  if (file.kind !== 'document') return <button className="library-media-row" onClick={() => onPreview(file)}>
    {file.kind === 'video' ? <Film size={15}/> : <ImageIcon size={15}/>}
    <span>{visualArtifactLabel(file)}</span><small>{formatBytes(file.size)}</small>
  </button>;
  const related = media && expanded ? relatedVisualArtifacts(file, media) : [];
  return <details className="library-document" onToggle={(event) => setExpanded(event.currentTarget.open)}>
    <summary><FileText size={15}/><span>{friendlyArtifactTitle(file)}</span><ChevronRight size={14}/></summary>
    {expanded && <div className="library-document-body"><DocumentBody file={file}/>
      {related.map((item) => <FileItem key={item.url} file={item} onPreview={onPreview}/>)}
    </div>}
  </details>;
}

function DocumentBody({file}: {file: Artifact}) {
  const doc = useDocument(file);
  if (!doc || doc.error) return <p className="library-note">{doc?.error || 'Loading…'}</p>;
  if (!isJsonArtifact(file)) return <p className="library-text">{String(doc.value ?? '')}</p>;
  return <StructuredDocument artifact={file} value={doc.value ?? null}/>;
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


function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function mediaUrl(artifact: Artifact): string {
  const separator = artifact.url.includes('?') ? '&' : '?';
  return `${artifact.url}${separator}updated=${encodeURIComponent(artifact.updatedAt)}`;
}

function visualArtifactLabel(artifact: Artifact): string {
  const scene = artifact.path.match(/(?:^|\/)scene_(\d+)(?:\/|$)/i)?.[1];
  const shot = artifact.path.match(/(?:^|\/)shots\/(\d+)(?:\/|$)/i)?.[1];
  const portrait = artifact.path.match(/(?:^|\/)character_portraits\/([^/]+)\/([^/]+)$/i);
  const base = artifact.name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (character) => character.toUpperCase());
  if (portrait) return `${portrait[1]} · ${base}`;
  const context = [];
  if (scene !== undefined) context.push(`Scene ${Number(scene) + 1}`);
  if (shot !== undefined) context.push(`Shot ${Number(shot) + 1}`);
  return context.length > 0 ? `${context.join(' · ')} · ${base}` : base;
}

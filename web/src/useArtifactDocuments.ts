import {useEffect, useRef, useState} from 'react';
import type {Artifact, JsonValue} from './types';

export function mediaUrl(file: Artifact, thumbnail = false) {
  const url = thumbnail && file.previewUrl ? file.previewUrl : file.url;
  return url + (url.includes('?') ? '&' : '?') + 'updated=' + encodeURIComponent(file.updatedAt);
}

export function useArtifactDocuments(files: Artifact[]) {
  const manifest = JSON.stringify(files.map(f => [f.path, mediaUrl(f)]));
  const cache = useRef(new Map<string, {url: string; value: JsonValue}>());
  const [attempt, retry] = useState(0);
  const [state, setState] = useState<{manifest: string; docs: Record<string, JsonValue>; errors: string[]}>();
  useEffect(() => {
    const abort = new AbortController();
    const sources: [string, string][] = JSON.parse(manifest);
    Promise.allSettled(sources.map(async ([path, url]) => {
      const cached = cache.current.get(path);
      if (cached?.url === url) return [path, cached.value] as const;
      const res = await fetch(url, {signal: abort.signal});
      if (!res.ok) throw new Error('Could not load artifact');
      const value = await res.json() as JsonValue;
      if (!abort.signal.aborted) cache.current.set(path, {url, value});
      return [path, value] as const;
    })).then(results => {
      if (!abort.signal.aborted) setState({manifest,
        docs: Object.fromEntries(results.flatMap(r => r.status === 'fulfilled' ? [r.value] : [])),
        errors: sources.filter((_, i) => results[i].status === 'rejected').map(([path]) => path)});
    });
    return () => abort.abort();
  }, [manifest, attempt]);
  return {docs: state?.docs, loading: state?.manifest !== manifest, errors: state?.errors || [], retry: () => retry(n => n + 1)};
}

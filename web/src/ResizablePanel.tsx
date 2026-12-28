import {useEffect, useRef, useState, type CSSProperties, type ReactNode} from 'react';

type Side = 'navigation' | 'storyboard';
const defaults = {navigation: 288, storyboard: 352};
const key = (side: Side) => 'vimax.panel-width.' + side;

function limits(side: Side, viewport: number, navigationWidth: number) {
  const left = side === 'navigation';
  const drawer = viewport <= (left ? 760 : 1040);
  // Leave room for the conversation even with both panels at their widest.
  const max = left ? Math.min(520, drawer ? viewport - 24 : Math.floor(viewport * .32))
    : drawer ? viewport - 24 : Math.min(1080, Math.floor(viewport * .66), viewport - navigationWidth - 360);
  return {min: Math.min(left ? 192 : 240, max), max};
}

export function ResizablePanel({side, className, children, showGrip = true}: {
  side: Side; className: string; children: ReactNode; showGrip?: boolean;
}) {
  const [preferred, setPreferred] = useState(() => {
    try {
      const saved = Number(window.localStorage.getItem(key(side)));
      if (Number.isFinite(saved) && saved > 0) return saved;
    } catch { /* unavailable storage */ }
    return defaults[side];
  });
  const [viewport, setViewport] = useState(window.innerWidth);
  const [navigationWidth, setNavigationWidth] = useState(defaults.navigation);
  useEffect(() => {
    const nav = side === 'storyboard' && document.getElementById('navigation-panel');
    if (!nav) return;
    const observer = new ResizeObserver(() => setNavigationWidth(Math.ceil(nav.getBoundingClientRect().width)));
    observer.observe(nav);
    return () => observer.disconnect();
  }, [side]);
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{x: number; start: number; last: number} | null>(null);
  useEffect(() => {
    const resize = () => setViewport(window.innerWidth);
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  const {min, max} = limits(side, viewport, navigationWidth);
  const clamp = (v: number) => Math.max(min, Math.min(max, Math.round(v)));
  const size = clamp(preferred);
  const direction = side === 'navigation' ? 1 : -1;
  const persist = (v: number) => {
    setPreferred(v);
    try { window.localStorage.setItem(key(side), String(v)); } catch { /* layout still applies */ }
  };
  return <aside id={side + '-panel'} className={className + (dragging ? ' is-resizing' : '')}
    style={{'--panel-width': size + 'px'} as CSSProperties}>
    {children}
    {showGrip && <div className={'panel-grip ' + side} role="separator" tabIndex={0}
      aria-label={'Resize ' + side} aria-controls={side + '-panel'} aria-orientation="vertical"
      aria-valuemin={min} aria-valuemax={max} aria-valuenow={size} aria-valuetext={size + ' pixels'}
      title={'Resize ' + side}
      onPointerDown={(e) => {
        if (e.button !== 0 || !e.isPrimary) return;
        e.preventDefault();
        // Keep the composer focused and dismiss any previous keyboard focus on the grip.
        e.currentTarget.blur();
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = {x: e.clientX, start: size, last: size};
        setDragging(true);
      }}
      onPointerMove={(e) => {
        if (!drag.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
        const next = clamp(drag.current.start + direction * (e.clientX - drag.current.x));
        drag.current.last = next;
        setPreferred(next);
      }}
      onLostPointerCapture={() => {
        if (drag.current) persist(drag.current.last);
        drag.current = null;
        setDragging(false);
      }}
      onDoubleClick={() => persist(defaults[side])}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 48 : 12;
        const next = {ArrowLeft: size - direction * step, ArrowRight: size + direction * step, Home: min, End: max}[e.key];
        if (next === undefined) return;
        e.preventDefault();
        persist(clamp(next));
      }}
    />}
  </aside>;
}

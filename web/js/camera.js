// Камера полотна: x,y — мировая точка в левом верхнем углу экрана, zoom ∈ [0.05, 4].
export const ZOOM_MIN = 0.05;
export const ZOOM_MAX = 4;
const clampZoom = (z) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z));
const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);

export function createCamera(init = {}, opts = {}) {
  const raf = opts.raf || ((fn) => requestAnimationFrame(fn));
  const now = opts.now || (() => performance.now());
  const reducedMotion = opts.reducedMotion ||
    (() => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches));
  let s = { x: +init.x || 0, y: +init.y || 0, zoom: clampZoom(+init.zoom || 1) };
  let anim = 0; // номер текущей анимации; 0 — нет
  let seq = 0;
  const subs = new Set();
  const emit = () => {
    for (const fn of [...subs]) fn(s);
  };
  const setState = (n) => {
    s = { x: n.x, y: n.y, zoom: clampZoom(n.zoom) };
    emit();
  };

  return {
    get: () => ({ ...s }),
    isAnimating: () => anim !== 0,
    set(n, { keepAnimation = false } = {}) {
      if (!keepAnimation) anim = 0;
      setState({ x: n.x ?? s.x, y: n.y ?? s.y, zoom: n.zoom ?? s.zoom });
    },
    screenToWorld: (p) => ({ x: p.x / s.zoom + s.x, y: p.y / s.zoom + s.y }),
    worldToScreen: (p) => ({ x: (p.x - s.x) * s.zoom, y: (p.y - s.y) * s.zoom }),
    panBy(dx, dy) {
      anim = 0;
      setState({ x: s.x - dx / s.zoom, y: s.y - dy / s.zoom, zoom: s.zoom });
    },
    zoomAt(p, factor) {
      anim = 0;
      const wx = p.x / s.zoom + s.x;
      const wy = p.y / s.zoom + s.y;
      const z = clampZoom(s.zoom * factor);
      setState({ x: wx - p.x / z, y: wy - p.y / z, zoom: z });
    },
    animateTo(target, ms = 300) {
      const to = { x: target.x ?? s.x, y: target.y ?? s.y, zoom: clampZoom(target.zoom ?? s.zoom) };
      if (ms <= 0 || reducedMotion()) {
        anim = 0;
        setState(to);
        return;
      }
      const from = { ...s };
      const t0 = now();
      const my = (anim = ++seq);
      const step = () => {
        if (anim !== my) return; // прервана жестом или новой анимацией
        const t = Math.min(1, (now() - t0) / ms);
        const k = easeOutCubic(t);
        setState({
          x: from.x + (to.x - from.x) * k,
          y: from.y + (to.y - from.y) * k,
          zoom: from.zoom + (to.zoom - from.zoom) * k,
        });
        if (t < 1) raf(step);
        else anim = 0;
      };
      raf(step);
    },
    onChange(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

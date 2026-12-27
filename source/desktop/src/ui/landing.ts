// The way into the Dock: the strip tucks into the badge while the badge falls into Skyhop's icon. The way out is the same,
// backwards. It moves pictures of both, by transform and opacity, so it stays smooth right across the screen.
import type { EngineEvent } from '../shared/ipc';
import type { Point } from './flight';

interface Picture extends Point {
  image: string;
  width: number;
  height: number;
}

interface Flight {
  strip?: Picture;
  badge?: Picture;
  icon?: Point; // the middle of it, in the Dock
  ms?: number;
  off?: boolean;
}

const ROUND = 22; // the badge's radius, and the strip's
const DOWN = 36; // from the top of its picture to its middle; the picture can be wider and taller than the badge
const INTO = 0.86; // the share of the way in after which the badge has arrived, and sinks into the icon
const TUCKED = 0.5; // and after which the strip is under the badge

let now: { box: HTMLElement; middle: Point; add: (strip: Picture) => Promise<void> } | undefined;

/** Into the Dock, with pictures of the strip and the badge; or, with `off`, the pictures go. */
export async function land(event: EngineEvent): Promise<void> {
  const { strip, badge, icon, ms, off } = event as Flight;
  clear();
  if (!off && strip && badge && icon && ms) await fly(badge, icon, ms, false, strip);
}

/** Out of the Dock. The badge sets off by itself; the picture of the strip follows, once there is one. */
export async function rise(event: EngineEvent): Promise<void> {
  const { strip, badge, icon, ms } = event as Flight;
  if (strip) return now?.add(strip);
  clear();
  if (badge && icon && ms) await fly(badge, icon, ms, true);
}

function clear(): void {
  now?.box.remove();
  now = undefined;
}

async function fly(badge: Picture, icon: Point, ms: number, out: boolean, strip?: Picture): Promise<void> {
  const middle = { x: badge.x + badge.width / 2, y: badge.y + DOWN };
  // One box in another for each movement: across, down, and into the icon.
  const [across, down, into] = [0, 1, 2].map(() => document.createElement('div'));
  across.className = 'falling';
  across.style.translate = `${middle.x}px ${middle.y}px`;
  across.append(down);
  down.append(into);

  const put = async (picture: Picture) => {
    const element = new Image(picture.width, picture.height);
    element.src = picture.image;
    Object.assign(element.style, { left: `${picture.x - middle.x}px`, top: `${picture.y - middle.y}px` });
    await element.decode();
    return element;
  };

  let start: CSSNumberish | null = null;
  /** `part` is its share of the way in, from the beginning; on the way out it plays backwards, at the end. */
  const play = (element: HTMLElement, frames: Keyframe[], part: number, easing = 'linear') => {
    const animation = element.animate(frames, {
      duration: ms * part,
      delay: out ? ms * (1 - part) : 0,
      direction: out ? 'reverse' : 'normal',
      easing,
      fill: 'both',
    });
    if (start !== null) animation.startTime = start;
    return animation;
  };
  const tuck = (card: HTMLElement, { x, y, width, height }: Picture) => {
    // Clipped to the circle under the badge, inside the picture's edge for the shadow.
    const left = middle.x - ROUND - x;
    const top = middle.y - ROUND - y;
    const rolled = `inset(${top}px ${width - left - 2 * ROUND}px ${height - top - 2 * ROUND}px ${left}px round ${ROUND}px)`;
    const frames = [
      { clipPath: `inset(0 round ${ROUND}px)` },
      { clipPath: rolled, opacity: 1, offset: 0.9 },
      { clipPath: rolled, opacity: 0 },
    ];
    play(card, frames, TUCKED, 'cubic-bezier(0.4, 0, 0.2, 1)');
  };

  const box = across;
  now = {
    box,
    middle,
    add: async (picture) => {
      const card = await put(picture);
      if (now?.box !== box) return;
      into.prepend(card);
      tuck(card, picture);
    },
  };
  if (out) into.style.opacity = '0'; // until it comes out of the icon
  into.append(await put(badge));
  const card = strip && (await put(strip));
  if (card) into.prepend(card);
  if (now?.box !== box) return;
  document.body.append(box);
  await nextFrame();
  await nextFrame(); // the pictures are on the screen now, right over the windows
  if (now?.box !== box) return;
  window.skyhop.ui('overlay:landing');

  const sideways = Math.min(icon.x, innerWidth - icon.x) < innerHeight - icon.y; // a Dock at the left or right
  const fall = 'cubic-bezier(0.5, 0, 0.85, 0.75)'; // faster and faster towards the Dock
  const drift = 'cubic-bezier(0.35, 0, 0.35, 1)';
  start = document.timeline.currentTime;
  play(across, [{ transform: 'none' }, { transform: `translateX(${icon.x - middle.x}px)` }], INTO, sideways ? fall : drift);
  play(down, [{ transform: 'none' }, { transform: `translateY(${icon.y - middle.y}px)` }], INTO, sideways ? drift : fall);
  play(
    into,
    [
      { transform: 'none', opacity: 1 },
      { transform: 'scale(0.9)', opacity: 1, offset: INTO - 0.06 },
      { transform: 'scale(0.4)', opacity: 0 },
    ],
    1,
  );
  if (card && strip) tuck(card, strip);
}

const nextFrame = () => new Promise(requestAnimationFrame);

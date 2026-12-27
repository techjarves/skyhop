// Where the badge sits, and the strip that unrolls from it. The badge is remembered by its centre, so it stays put
// while the windows around it grow.
export interface Point {
  x: number;
  y: number;
}
interface Size {
  width: number;
  height: number;
}
type Box = Point & Size;

const BADGE = 72; // the badge and its glow; the label goes underneath
const LABELLED: Size = { width: 156, height: 112 };
const EDGE = 12;

/** Top right, out of the way of most windows' own buttons. */
export const homeOf = (area: Box): Point => ({ x: area.x + area.width - EDGE - BADGE / 2, y: area.y + EDGE + BADGE / 2 });

/** The window for a badge centred on `at`, always wholly on the screen. */
export function boxAround(at: Point, labelled: boolean, area: Box): Box {
  const size = labelled ? LABELLED : { width: BADGE, height: BADGE };
  const clamp = (value: number, low: number, room: number) => Math.round(Math.max(low, Math.min(value, low + room)));
  return {
    ...size,
    x: clamp(at.x - size.width / 2, area.x, area.width - size.width),
    y: clamp(at.y - BADGE / 2, area.y, area.height - size.height),
  };
}

export const centreOf = (box: Box): Point => ({ x: box.x + box.width / 2, y: box.y + BADGE / 2 });

/** A box with round corners, as rows of pixels, for desktops that can't show see-through windows. */
export function rounded({ x, y, width, height }: Box, radius: number): Box[] {
  const rows: Box[] = [{ x, y: y + radius, width, height: height - 2 * radius }];
  for (let row = 0; row < radius; row++) {
    const inset = radius - Math.round(Math.sqrt(radius * radius - (radius - row - 0.5) ** 2));
    const strip = { x: x + inset, width: width - 2 * inset, height: 1 };
    rows.push({ ...strip, y: y + row }, { ...strip, y: y + height - 1 - row });
  }
  return rows.filter((row) => row.height > 0);
}

/** The badge's outline there; without it the badge would sit in a black box. The sizes match beacon.css. */
export function outline(labelled: boolean, closable: boolean): Box[] {
  const middle = (labelled ? LABELLED.width : BADGE) / 2;
  return [
    ...rounded({ x: middle - ROUND, y: BADGE / 2 - ROUND, width: 2 * ROUND, height: 2 * ROUND }, ROUND),
    ...(closable ? rounded({ x: middle + 7, y: 8, width: 20, height: 20 }, 10) : []),
    ...(labelled ? rounded({ x: middle - 68, y: 68, width: 136, height: 34 }, 17) : []),
  ];
}

// -- the strip ----------------------------------------------------------------

const ROUND = 22; // the badge's radius, and the strip's: the badge is its left end
// side, above, below: room in the window for the shadow. With one row the window is under 60 px tall, which is where tools
// that list an app's windows stop counting it as one.
export const STRIP = { width: 300, side: 14, above: 5, below: 10, round: ROUND, tallest: 380 };

/** Answers and questions grow up from the strip's row where there is no room below it. */
export const growsUp = (at: Point, area: Box): boolean =>
  at.y - ROUND + STRIP.tallest > area.y + area.height && at.y > area.y + area.height / 2;

/** How far a badge centred on `x` moves left, once it is open, for the strip to fit beside it. */
export const overhang = (x: number, area: Box): number => Math.max(0, Math.round(x - ROUND + STRIP.width + EDGE - (area.x + area.width)));

/** The window for a strip whose card is `height` tall, with the badge centred on `at` as its left end. */
export function stripFrom(at: Point, up: boolean, height: number): Box {
  const { width, side, above, below } = STRIP;
  return {
    width: width + 2 * side,
    height: height + above + below,
    x: Math.round(at.x - ROUND) - side,
    y: Math.round(up ? at.y + ROUND - height : at.y - ROUND) - above,
  };
}

export interface Saved {
  at: Point | null; // null until it has been dragged
  hidden: boolean;
}

/** What was saved last time; anything unusable in it is left out. */
export function readSaved(text: string): Saved {
  try {
    const { x, y, hidden } = JSON.parse(text) as Partial<Point> & { hidden?: boolean };
    const placed = typeof x === 'number' && typeof y === 'number' && Number.isFinite(x) && Number.isFinite(y);
    return { at: placed ? { x, y } : null, hidden: hidden === true };
  } catch {
    return { at: null, hidden: false };
  }
}

// Where the permission guide goes, worked out from what its helper prints.
interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Sighting {
  bounds: Box | null; // null while System Settings isn't the window in front
  titled: boolean;
}

/** One line from the helper; undefined when it can't be read. */
export function readSighting(line: string): Sighting | undefined {
  try {
    const { x, y, width, height, titled } = JSON.parse(line) as Partial<Box> & { titled?: boolean };
    const whole = [x, y, width, height].every((value) => typeof value === 'number' && Number.isFinite(value));
    return {
      bounds: whole ? { x: Math.round(x!), y: Math.round(y!), width: Math.round(width!), height: Math.round(height!) } : null,
      titled: titled === true,
    };
  } catch {
    return undefined;
  }
}

const GAP = 10;

/** Centred just under the window, or over its lower edge when there's no room, and always on the screen. */
export function beside(win: Box, size: { width: number; height: number }, area: Box): Box {
  const clamp = (value: number, low: number, high: number) => Math.round(Math.max(low, Math.min(value, high)));
  return {
    ...size,
    x: clamp(win.x + (win.width - size.width) / 2, area.x, area.x + area.width - size.width),
    y: clamp(win.y + win.height + GAP, area.y, area.y + area.height - size.height),
  };
}

// Which microphone Skyhop listens through: a small picture of it, and its name in words.

export type Microphone = { name: string; kind: string };

const PICTURES: Record<string, string> = {
  bluetooth: 'M4 14.5V12a8 8 0 0 1 16 0v2.5M4 14h2.6v6H5.2A1.2 1.2 0 0 1 4 18.8zM20 14h-2.6v6h1.4A1.2 1.2 0 0 0 20 18.8z',
  builtin: 'M5.5 5h13v10h-13zM2.5 19h19',
  usb: 'M8 10V3.5h8V10M6 10h12v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4zM12 19v3',
  phone: 'M7.5 2.5h9v19h-9zM11 18.2h2',
};
const KINDS: Record<string, string> = { bluetooth: 'Bluetooth', builtin: 'built in', usb: 'USB', phone: 'phone' };

/** Draw it in `place`, which hides when there is nothing to show. */
export function picture(place: HTMLElement, microphone: Microphone | null): void {
  const path = microphone ? PICTURES[microphone.kind] : undefined;
  place.hidden = !path;
  place.dataset.kind = microphone?.kind ?? '';
  if (path) place.querySelector('path')!.setAttribute('d', path);
}

/** "AirPods (Bluetooth)"; the kind is left out when the name says it, or nobody knows. */
export function named({ name, kind }: Microphone): string {
  const word = KINDS[kind];
  return !word || name.toLowerCase().includes(word.toLowerCase()) ? name : `${name} (${word})`;
}

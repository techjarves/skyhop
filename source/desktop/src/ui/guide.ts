import './base.css';
import './guide.css';
import icon from '../../assets/icon.png';
import type { PermissionName } from '../shared/ipc';

const api = window.skyhop;
const $ = <T extends Element>(selector: string) => document.querySelector<T>(selector)!;
$<HTMLImageElement>('.app img').src = icon;

const LISTS: Record<PermissionName, string> = {
  screen: 'So it can see the screen during a task.',
  accessibility: 'So it can move the pointer and type.',
};

api.onEvent((event) => {
  if (event.type !== 'guide') return;
  const name = event.name as PermissionName;
  const finished = event.finished === true;
  document.body.toggleAttribute('data-finished', finished);
  $('.count').textContent = finished ? '' : name === 'screen' ? 'Screen Recording' : 'Accessibility';
  $('h1').textContent = finished ? 'All set' : 'Drag Skyhop into the list above';
  const text = $('.text');
  if (finished) {
    text.textContent = 'Restart Skyhop in its own window to finish.';
    return;
  }
  const reveal = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'link-btn',
    textContent: 'show it in Finder',
  });
  reveal.dataset.action = 'reveal';
  text.replaceChildren(`${LISTS[name]} Won't drop? You can `, reveal, '.');
});

$('.app').addEventListener('dragstart', (event) => {
  event.preventDefault(); // the main process drags the real app instead of this picture
  api.ui('guide:drag');
});

document.addEventListener('click', (event) => {
  const action = (event.target as HTMLElement).closest<HTMLElement>('[data-action]')?.dataset.action;
  if (action === 'reveal') api.ui('guide:reveal');
  if (action === 'close') api.ui('guide:close');
});

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { downloadWords, insecure, keyWords, plain, stepsFor } from './setup-steps.ts';

const allowed = { needed: true, screen: true, accessibility: true, restart: false };
const none = { needed: false, screen: true, accessibility: true, restart: false };

test('a first start on a Mac shows every step, elsewhere no permissions', () => {
  const first = { locked: false, config: { onboarded: false, voice: false } };
  assert.deepEqual(stepsFor(first, { ...allowed, screen: false }), ['model', 'permissions', 'tour', 'voice', 'try']);
  assert.deepEqual(stepsFor(first, none), ['model', 'tour', 'voice', 'try']);
});

test('a Linux desktop that asks, and Windows, get the step too', () => {
  const first = { locked: false, config: { onboarded: false, voice: false } };
  const asks = { needed: true, screen: false, accessibility: false, restart: false, shortcut: false };
  assert.deepEqual(stepsFor(first, asks), ['model', 'permissions', 'tour', 'voice', 'try']);
  const windows = { needed: true, screen: false, accessibility: false, restart: false, system: 'windows' as const };
  assert.deepEqual(stepsFor(first, windows), ['model', 'permissions', 'tour', 'voice', 'try']);
});

test('voice is not offered again once it is on', () => {
  assert.deepEqual(stepsFor({ locked: false, config: { onboarded: true, voice: true } }, none), ['model', 'tour', 'try']);
});

test('a download says how much, how fast and how long', () => {
  assert.equal(downloadWords(120e6, 666e6, 2.8e6), '120 of 666 MB at 2.8 MB/s, about 3 min left');
  assert.equal(downloadWords(640e6, 666e6, 2.8e6), '640 of 666 MB at 2.8 MB/s, less than a minute left');
  assert.equal(downloadWords(120e6, 666e6, 0), '120 of 666 MB. Waiting for the internet…');
});

test('a drive that is set up only asks for what this computer lacks', () => {
  const back = { locked: true, config: { onboarded: true, voice: false } };
  assert.deepEqual(stepsFor(back, allowed), ['unlock']);
  assert.deepEqual(stepsFor(back, { ...allowed, accessibility: false }), ['unlock', 'permissions']);
});

test('only plain http to another computer is called insecure', () => {
  assert.equal(insecure('http://192.168.1.5:8000/v1'), true);
  assert.equal(insecure('http://localhost:11434/v1'), false);
  assert.equal(insecure('https://api.example.com/v1'), false);
  assert.equal(insecure('not a url'), false);
});

test('a shortcut is named the way this computer names its keys', () => {
  assert.equal(keyWords('<ctrl>+<alt>+<space>', true), 'Ctrl + Option + Space');
  assert.equal(keyWords('<cmd>+<alt>+k', false), 'Win + Alt + K');
});

test('errors lose the plumbing', () => {
  assert.equal(plain(new Error("Error invoking remote method 'engine:request': Error: No")), 'No');
});

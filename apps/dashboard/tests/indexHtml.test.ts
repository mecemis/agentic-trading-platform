// Node test, outside the browser-only src project. The browser asks for
// /favicon.ico when the page names no icon, and that 404 lands in every page's
// console.

import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const ROOT = resolve(import.meta.dirname, '..');

describe('index.html', () => {
  it('links an icon that the build serves from public/', () => {
    const html = readFileSync(resolve(ROOT, 'index.html'), 'utf8');
    const href = /<link[^>]+rel="icon"[^>]+href="\/([^"]+)"/.exec(html)?.[1];

    expect(href).toBeDefined();
    expect(existsSync(resolve(ROOT, 'public', href ?? ''))).toBe(true);
  });
});

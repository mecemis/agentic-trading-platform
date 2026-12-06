// Node 25+ defines its own `localStorage` / `sessionStorage` globals (empty
// unless --localstorage-file is given). Vitest copies jsdom's window onto the
// global object without overwriting keys that already exist, so on those Node
// versions tests saw Node's storage, not jsdom's, and every storage access
// failed. Point both names back at jsdom's implementation. Imported before
// anything that may touch storage at module load (i18n reads the locale).
interface JsdomGlobal {
  readonly jsdom?: { readonly window: Window };
}

const dom = (globalThis as JsdomGlobal).jsdom;
if (dom) {
  for (const name of ['localStorage', 'sessionStorage'] as const) {
    Object.defineProperty(globalThis, name, {
      configurable: true,
      get: () => dom.window[name],
    });
  }
}

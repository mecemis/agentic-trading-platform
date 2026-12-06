import './webStorage';
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach } from 'vitest';
import i18n from '@/i18n';

// i18n is initialized by the import above; pin tests to English so existing
// text assertions stay locale-stable (roadmap D8). TR-specific tests switch
// locale explicitly and restore it.
void i18n.changeLanguage('en');

// jsdom has no ResizeObserver; recharts' ResponsiveContainer requires it.
// A no-op stub keeps chart-bearing components mountable in tests.
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class ResizeObserver {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  };
}

afterEach(() => {
  cleanup();
});

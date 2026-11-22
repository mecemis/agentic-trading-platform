// Catalog-parity gate (D8): every namespace registered in i18n `resources`
// must have identical key sets and identical interpolation placeholders in
// EN and TR. A missing TR key would silently fall back to English at runtime
// — this test turns that into a CI failure instead.
import { describe, expect, test } from "vitest";

import { resources } from "@/i18n";

type Tree = { [key: string]: string | Tree };

function flatten(tree: Tree, prefix = ""): Map<string, string> {
  const out = new Map<string, string>();
  for (const [key, value] of Object.entries(tree)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") {
      out.set(path, value);
    } else {
      for (const [subPath, subValue] of flatten(value, path)) {
        out.set(subPath, subValue);
      }
    }
  }
  return out;
}

function placeholders(text: string): string[] {
  return [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort();
}

const namespaces = Object.keys(resources.en) as (keyof typeof resources.en)[];

describe.each(namespaces)("catalog parity: %s", (ns) => {
  const en = flatten(resources.en[ns] as Tree);
  const tr = flatten(resources.tr[ns] as Tree);

  test("EN and TR define exactly the same keys", () => {
    expect([...tr.keys()].sort()).toEqual([...en.keys()].sort());
  });

  test("every key uses the same interpolation placeholders in both locales", () => {
    for (const [key, enText] of en) {
      const trText = tr.get(key);
      if (trText === undefined) continue; // key-set mismatch already failed above
      expect({ key, placeholders: placeholders(trText) }).toEqual({
        key,
        placeholders: placeholders(enText),
      });
    }
  });

  test("no empty translations", () => {
    for (const [key, text] of [...en, ...tr]) {
      expect({ key, empty: text.trim() === "" }).toEqual({ key, empty: false });
    }
  });
});

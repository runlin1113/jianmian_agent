import assert from "node:assert/strict";
import { test, beforeEach } from "node:test";
import { Store, KEY_V2 } from "../../apps/web/js/state.js";
import { normalizeProfile } from "../../apps/web/js/local-data.js";

beforeEach(() => {
  const values = new Map();
  globalThis.localStorage = {getItem: k => values.get(k) ?? null,
    setItem: (k, v) => values.set(k, String(v)), removeItem: k => values.delete(k),
    key: i => [...values.keys()][i], get length() { return values.size; }};
  globalThis.document = {querySelector: () => null};
});

test("damaged draft opens a recoverable empty document and preserves the source", () => {
  localStorage.setItem(KEY_V2, "{broken");
  const store = new Store({});
  assert.deepEqual(store.doc.modules, []);
  assert.ok(store.warnings.length);
  assert.equal(localStorage.getItem(`${KEY_V2}_recovery`), "{broken");
});

test("valid JSON with an invalid document schema is quarantined too", () => {
  localStorage.setItem(KEY_V2, JSON.stringify({modules: "not-an-array"}));
  const store = new Store({});
  assert.deepEqual(store.doc.modules, []);
  assert.equal(localStorage.getItem(`${KEY_V2}_recovery`), JSON.stringify({modules:"not-an-array"}));
});

test("backup includes confirmed profile facts and restores old document-only backups", () => {
  const store = new Store({});
  store.profile = {facts: [{id:"a",kind:"skill",text:"我负责 Flask 接口"}]};
  const saved = JSON.parse(store.exportJson());
  assert.equal(saved.profile.facts[0].id, "a");
  const restored = new Store({});
  restored.importJson(JSON.stringify(saved));
  assert.equal(restored.profile.facts[0].id, "a");
  restored.importJson(JSON.stringify({document:saved.document}));
  assert.equal(restored.profile.facts.length, 1);
});

test("profile categories accept expanded kinds and retain legacy kinds", () => {
  const result = normalizeProfile({facts:[
    {id:"old",kind:"skill",text:"我掌握 Python"},
    {id:"edu",kind:"education",text:"本科就读计算机专业"},
    {id:"growth",kind:"growth",text:"通过复盘提升项目协作能力"},
  ]});
  assert.deepEqual(result.facts.map(f => f.kind), ["skill","education","growth"]);
});

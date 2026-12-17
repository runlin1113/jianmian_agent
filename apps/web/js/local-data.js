/* Browser persistence boundaries shared by profile, backup and privacy controls. */
export const PROFILE_KEY = "jianmian_profile_v1";
const KINDS = new Set(["fact", "project", "skill", "preference", "interest", "job_preference",
  "basic", "education", "internship", "campus", "growth", "certification"]);

export function normalizeProfile(raw) {
  if (!raw || !Array.isArray(raw.facts)) throw new Error("档案格式不正确");
  if (raw.facts.length > 200) throw new Error("档案最多保存 200 条事实");
  const ids = new Set();
  const facts = raw.facts.map(fact => {
    if (!fact || typeof fact.id !== "string" || !fact.id || fact.id.length > 100 || ids.has(fact.id)
      || !KINDS.has(fact.kind) || typeof fact.text !== "string" || fact.text.trim().length < 4
      || fact.text.length > 1000) throw new Error("档案含无效或重复事实，请检查备份");
    ids.add(fact.id);
    return {id:fact.id, kind:fact.kind, text:fact.text.trim(), sourceRef:String(fact.sourceRef || "local").slice(0,200),
      confirmedAt:fact.confirmedAt || new Date().toISOString(), locked:Boolean(fact.locked)};
  });
  return {facts};
}

export function loadProfile() {
  try { return normalizeProfile(JSON.parse(localStorage.getItem(PROFILE_KEY) || '{"facts":[]}')); }
  catch { return {facts:[], recoveryNeeded:true}; }
}

export function saveProfile(profile) {
  const normalized = normalizeProfile(profile);
  localStorage.setItem(PROFILE_KEY, JSON.stringify(normalized));
  return normalized;
}

export function clearLocalData(storage = localStorage) {
  const keys = Array.from({length:storage.length}, (_, i) => storage.key(i));
  for (const key of keys) if (key?.startsWith("jianmian_")) storage.removeItem(key);
}

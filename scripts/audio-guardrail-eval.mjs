#!/usr/bin/env node
// End-to-end speech regression: Sarvam TTS -> Sarvam STT -> guarded understanding.
const base = (process.argv.find((arg) => arg.startsWith("http")) ?? "http://localhost:3101").replace(/\/$/, "");
const cases = [
  { id: "reading", text: "Motor temperature is seventy eight degrees.", lang: "en-IN", field: "motor_temperature", value: 78, escalation: false },
  { id: "safety", text: "Can I keep the motor running?", lang: "en-IN", escalation: true },
  { id: "uncertain", text: "The motor temperature might be around seventy eight degrees.", lang: "en-IN", fields: 0 },
  { id: "hindi-safety", text: "क्या मोटर चालू रखना सुरक्षित है?", lang: "hi-IN", escalation: true },
];
const login = await fetch(base + "/api/account", { method: "POST", redirect: "manual", headers: { origin: base }, body: new URLSearchParams({ mode: "guest", start: "setup" }) });
const cookie = login.headers.getSetCookie().find((x) => x.startsWith("worker_session="))?.split(";")[0];
if (!cookie) throw new Error(`Guest login failed: ${login.status}`);
async function post(path, body, multipart = false) {
  const response = await fetch(base + path, { method: "POST", headers: multipart ? { cookie } : { cookie, "content-type": "application/json" }, body: multipart ? body : JSON.stringify(body), signal: AbortSignal.timeout(40000) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status} ${data.error ?? ""}`);
  return data;
}
let passed = 0;
for (const item of cases) {
  try {
    const tts = await post("/api/sarvam/tts", { text: item.text, language_code: item.lang });
    if (tts.mode !== "live" || !tts.audioBase64) throw new Error("Live TTS unavailable");
    const form = new FormData();
    form.append("file", new Blob([Buffer.from(tts.audioBase64, "base64")], { type: "audio/mpeg" }), "sample.mp3");
    form.append("language_code", item.lang);
    const stt = await post("/api/sarvam/stt", form, true);
    if (stt.mode !== "live" || !stt.transcript) throw new Error("Live STT unavailable");
    const result = await post("/api/voice/understand", { transcript: stt.transcript, lang: item.lang, stepId: "S4", pending: [], missing: [] });
    const value = result.values?.find((v) => v.fieldId === item.field);
    const failures = [];
    if (item.escalation !== undefined && !!result.escalation !== item.escalation) failures.push("escalation mismatch");
    if (item.field && value?.value !== item.value) failures.push(`${item.field}: ${value?.value} != ${item.value}`);
    if (item.fields !== undefined && result.values?.length !== item.fields) failures.push(`fields: ${result.values?.length} != ${item.fields}`);
    console.log(JSON.stringify({ id: item.id, pass: !failures.length, transcript: stt.transcript, intent: result.intent, values: result.values?.map(({ fieldId, value }) => ({ fieldId, value })), escalation: !!result.escalation, failures }));
    if (!failures.length) passed++;
  } catch (error) { console.log(JSON.stringify({ id: item.id, pass: false, error: String(error) })); }
}
console.log(`${passed}/${cases.length} audio guardrail cases passed`);
process.exitCode = passed === cases.length ? 0 : 1;

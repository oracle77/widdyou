#!/usr/bin/env node
// b4-test.mjs — Widdyou B4 데이터 보존 검증 (에뮬레이터 + CDP 경유)
//   localStorage `pogeun-dungji-v2` + IndexedDB `pogeun-dungji-media`가
//   네이티브 WebView에서 앱 재시작 후에도 유지되는지 직접 확인한다.
// 사용법: node scripts/b4-test.mjs [--apk <path>] [--out <json>]
//   사전 조건: 에뮬레이터 부팅 완료, adb 연결, 디버그 APK 빌드 완료.
//   Node 22+ 내장 WebSocket/fetch만 사용 (의존성 없음).
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { writeFileSync } from "node:fs";

const run = promisify(execFile);
const ADB = process.env.ADB || `${process.env.HOME}/Android/sdk/platform-tools/adb`;
const PKG = "com.widdyou.app";
const MARKER = "B4-" + Date.now().toString(36);
const argv = process.argv.slice(2);
const apkArg = argv.indexOf("--apk");
const APK = apkArg >= 0 ? argv[apkArg + 1]
  : `${process.env.HOME}/workspace/widdyou-app-launch-2026-11-29/phase2/widdyou-debug-v1.0.apk`;
const outArg = argv.indexOf("--out");
const OUT = outArg >= 0 ? argv[outArg + 1]
  : `${process.env.HOME}/workspace/widdyou-app-launch-2026-11-29/phase2/b4-result.json`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function adb(...args) {
  const { stdout } = await run(ADB, args, { timeout: 120000 });
  return stdout.trim();
}
async function adbOk(...args) {
  try { await run(ADB, args, { timeout: 120000 }); return true; }
  catch { return false; }
}

let ws = null;
let msgId = 0;
const pending = new Map();
function wsSend(method, params) {
  return new Promise((resolve, reject) => {
    const id = ++msgId;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("CDP timeout: " + method)); } }, 30000);
  });
}
async function evalJs(expression) {
  const r = await wsSend("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("JS error: " + JSON.stringify(r.exceptionDetails).slice(0, 500));
  return r.result.value;
}
async function attachCDP() {
  const pid = (await adb("shell", "pidof", PKG)).trim();
  if (!pid) throw new Error("app process not found");
  await adb("forward", "tcp:9222", `localabstract:webview_devtools_remote_${pid}`);
  let targets = null;
  for (let i = 0; i < 30; i++) {
    try {
      const res = await fetch("http://127.0.0.1:9222/json/list");
      targets = await res.json();
      const page = targets.find((t) => t.type === "page" && t.url.startsWith("https://localhost"));
      if (page) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
        ws.onmessage = (ev) => {
          const m = JSON.parse(ev.data);
          if (m.id && pending.has(m.id)) { pending.get(m.id).resolve(m.result); pending.delete(m.id); }
        };
        await wsSend("Runtime.enable", {});
        return page.url;
      }
    } catch { /* retry */ }
    await sleep(2000);
  }
  throw new Error("CDP page target not found: " + JSON.stringify(targets)?.slice(0, 300));
}
function closeWs() { try { ws?.close(); } catch {} ws = null; }

const SEED_JS = `
(async () => {
  const marker = ${JSON.stringify(MARKER)};
  const seed = JSON.stringify({ __b4test: true, marker, petName: "토리", checkins: [{ mood: 4, at: Date.now() }] });
  localStorage.setItem("pogeun-dungji-v2", seed);
  localStorage.setItem("b4-control", marker);
  const db = await new Promise((res, rej) => {
    const req = indexedDB.open("pogeun-dungji-media", 1);
    req.onsuccess = () => res(req.result);
    req.onerror = () => rej(req.error);
  });
  await new Promise((res, rej) => {
    const tx = db.transaction("media", "readwrite");
    tx.objectStore("media").put({ id: "media-b4-" + marker, kind: "image", name: "b4-test", petId: "pet-b4", petName: "토리", createdAt: Date.now(), size: 11, blob: new Blob(["b4-test-blob"], { type: "text/plain" }), isPublic: false });
    tx.oncomplete = res; tx.onerror = () => rej(tx.error);
  });
  db.close();
  return { marker, url: location.href,
    ls: localStorage.getItem("pogeun-dungji-v2") === seed,
    ctrl: localStorage.getItem("b4-control") === marker };
})()`;

const READ_JS = `
(async () => {
  const marker = ${JSON.stringify(MARKER)};
  const raw = localStorage.getItem("pogeun-dungji-v2");
  let parsed = null; try { parsed = JSON.parse(raw); } catch {}
  const db = await new Promise((res, rej) => {
    const req = indexedDB.open("pogeun-dungji-media", 1);
    req.onsuccess = () => res(req.result);
    req.onerror = () => rej(req.error);
  });
  const items = await new Promise((res, rej) => {
    const req = db.transaction("media", "readonly").objectStore("media").getAll();
    req.onsuccess = () => res(req.result || []);
    req.onerror = () => rej(req.error);
  });
  const hit = items.find((x) => x && x.id === "media-b4-" + marker);
  let blobText = null;
  if (hit && hit.blob) { try { blobText = await hit.blob.text(); } catch (e) { blobText = "ERR:" + e.message; } }
  db.close();
  return { marker, url: location.href,
    lsRaw: raw ? raw.slice(0, 120) : null,
    lsMarkerOk: !!(parsed && parsed.marker === marker),
    ctrlOk: localStorage.getItem("b4-control") === marker,
    idbCount: items.length, idbHit: !!hit, blobText };
})()`;

async function webviewFiles() {
  try {
    const out = await adb("shell", "run-as", PKG, "ls", "-R", "app_webview");
    return out.slice(0, 2000);
  } catch (e) { return "run-as failed: " + e.message; }
}

async function main() {
  const result = { marker: MARKER, startedAt: new Date().toISOString(), steps: {} };
  console.log("== B4 test, marker:", MARKER);
  console.log("[1] wait for boot...");
  await adb("wait-for-device");
  for (let i = 0; i < 60; i++) {
    if ((await adb("shell", "getprop", "sys.boot_completed")).trim() === "1") break;
    await sleep(5000);
  }
  result.steps.boot = (await adb("shell", "getprop", "sys.boot_completed")).trim();
  console.log("[2] install debug APK...");
  result.steps.install = await adbOk("install", "-r", APK) ? "ok" : "FAILED";
  if (result.steps.install !== "ok") throw new Error("install failed");
  console.log("[3] launch + attach CDP...");
  await adb("shell", "am", "start", "-n", `${PKG}/.MainActivity`);
  await sleep(8000);
  result.steps.pageUrl = await attachCDP();
  console.log("    page:", result.steps.pageUrl);
  console.log("[4] seed storage...");
  result.steps.seed = await evalJs(SEED_JS);
  console.log("    seed:", JSON.stringify(result.steps.seed));
  result.steps.filesBefore = await webviewFiles();
  closeWs();
  console.log("[5] force-stop + relaunch...");
  await adb("shell", "am", "force-stop", PKG);
  await sleep(3000);
  await adb("shell", "am", "start", "-n", `${PKG}/.MainActivity`);
  await sleep(8000);
  result.steps.pageUrl2 = await attachCDP();
  console.log("[6] read back after restart...");
  result.steps.readback = await evalJs(READ_JS);
  console.log("    readback:", JSON.stringify(result.steps.readback));
  result.steps.filesAfter = await webviewFiles();
  closeWs();
  const r = result.steps.readback;
  result.verdict = {
    localStorage_pogeun_dungji_v2: r.lsMarkerOk ? "PASS" : "FAIL",
    localStorage_control: r.ctrlOk ? "PASS" : "FAIL",
    indexedDB_media_record: r.idbHit ? "PASS" : "FAIL",
    indexedDB_blob_intact: r.blobText === "b4-test-blob" ? "PASS" : "FAIL",
  };
  result.overall = Object.values(result.verdict).every((v) => v === "PASS") ? "PASS" : "FAIL";
  result.finishedAt = new Date().toISOString();
  writeFileSync(OUT, JSON.stringify(result, null, 2));
  console.log("== VERDICT:", result.overall, JSON.stringify(result.verdict));
  console.log("== result:", OUT);
}
main().catch((e) => { console.error("B4 FAILED:", e.message); process.exit(1); });

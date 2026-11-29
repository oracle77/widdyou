#!/usr/bin/env python3
"""build-manual.py — Widdyou Android 수동 빌드 (AGP/Gradle 없이).

배경: 이 VM에서는 Java 프로세스의 TCP가 샌드박스 정책으로 차단돼
Gradle이 의존성을 받을 수 없다. 그래서 aapt2/javac/d8/apksigner/
bundletool을 직접 엮어 AGP가 하던 일을 그대로 재현한다:
  1. AAR 전개 (classes.jar / res / AndroidManifest / assets)
  2. 매니페스트 병합 (앱 + 각 AAR의 application 자식·권한)
  3. aapt2 compile + link (proto format, R.java 생성)
  4. javac (앱 + Capacitor 라이브러리 소스, Java 21)
  5. d8 dex (minSdk 24)
  6. APK 조립 → zipalign → apksigner (debug / release)
  7. AAB 조립 → bundletool build-bundle → jarsigner (업로드 키)

사용법:
  python3 scripts/build-manual.py --flavor debug|release [--skip-aab]
산출물: build/manual/<flavor>/widdyou-<flavor>.apk
        build/manual/release/widdyou-release.aab (release만, --skip-aab 제외 시)
환경: scripts/android-env.sh 를 source 한 뒤 실행 (JAVA_HOME 등).
"""
import argparse
import os
import shutil
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

APP_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
ANDROID_DIR = os.path.join(APP_DIR, "android")
CAP_LIB = os.path.join(APP_DIR, "node_modules", "@capacitor", "android", "capacitor", "src", "main")
DEPS = os.path.join(APP_DIR, "deps-maven")
BUILD = os.path.join(APP_DIR, "build", "manual")
APP_ID = "com.widdyou.app"
VERSION_CODE = "1"
VERSION_NAME = "1.0"
MIN_SDK = "24"
TARGET_SDK = "36"

ANDROID_HOME = os.environ.get("ANDROID_HOME") or os.path.expanduser("~/Android/sdk")
JDK21 = os.path.expanduser("~/Android/jdk21")
BT = os.path.join(ANDROID_HOME, "build-tools", "36.0.0")
PLATFORM = os.path.join(ANDROID_HOME, "platforms", "android-36", "android.jar")
AAPT2 = os.path.join(BT, "aapt2")
D8 = os.path.join(BT, "d8")
ZIPALIGN = os.path.join(BT, "zipalign")
APKSIGNER = os.path.join(BT, "apksigner")
JAVAC = os.path.join(JDK21, "bin", "javac")
JAVA = os.path.join(JDK21, "bin", "java")
KEYTOOL = os.path.join(JDK21, "bin", "keytool")
JARSIGNER = os.path.join(JDK21, "bin", "jarsigner")
BUNDLETOOL = os.path.join(APP_DIR, "build", "manual", "tools", "bundletool-all-1.18.2.jar")
KEYDIR = os.path.expanduser("~/workspace/widdyou-app-launch-2026-11-29/keys")

NS_ANDROID = "http://schemas.android.com/apk/res/android"
ET.register_namespace("android", NS_ANDROID)


def run(cmd, cwd=None, env=None):
    shown = " ".join(str(c) for c in cmd)
    # 비밀번호가 명령줄에 들어가면 로그에 노출되므로 마스킹한다.
    import re as _re
    shown = _re.sub(r"pass:\S+", "pass:***", shown)
    print("  $ " + shown)
    e = dict(os.environ)
    e["PATH"] = os.path.join(JDK21, "bin") + ":" + e.get("PATH", "")
    if env:
        e.update(env)
    r = subprocess.run(cmd, cwd=cwd, env=e)
    if r.returncode != 0:
        raise SystemExit(f"FAILED ({r.returncode}): {' '.join(str(c) for c in cmd)}")


def a_name(tag):
    return tag.split('}')[-1]


# ---------------------------------------------------------------- AAR 전개
def extract_aars(work):
    """deps-maven의 모든 AAR/JAR을 전개. 반환: lib 정보 목록."""
    libs = []
    for root, _dirs, files in os.walk(DEPS):
        for f in files:
            if f.endswith(".aar"):
                path = os.path.join(root, f)
                rel = os.path.relpath(path, DEPS)
                name = rel.replace(os.sep, "_")[:-4]
                out = os.path.join(work, "aar", name)
                os.makedirs(out, exist_ok=True)
                with zipfile.ZipFile(path) as z:
                    z.extractall(out)
                manifest = os.path.join(out, "AndroidManifest.xml")
                pkg = None
                if os.path.exists(manifest):
                    try:
                        pkg = ET.parse(manifest).getroot().get("package")
                    except ET.ParseError:
                        pkg = None
                libs.append({"name": name, "dir": out, "package": pkg,
                             "res": os.path.join(out, "res") if os.path.isdir(os.path.join(out, "res")) else None,
                             "manifest": manifest if os.path.exists(manifest) else None,
                             "classes": os.path.join(out, "classes.jar") if os.path.exists(os.path.join(out, "classes.jar")) else None,
                             "assets": os.path.join(out, "assets") if os.path.isdir(os.path.join(out, "assets")) else None})
    return libs


# ---------------------------------------------------------------- 매니페스트 병합
def merge_manifests(app_manifest, libs, out_path, debuggable=False):
    tree = ET.parse(app_manifest)
    root = tree.getroot()
    # Capacitor 템플릿 매니페스트에는 package 속성이 없다(namespace를
    # build.gradle이 대신함). aapt2 link는 package를 요구하므로 주입한다.
    if not root.get("package"):
        root.set("package", APP_ID)
    app_el = root.find("application")
    if debuggable:
        # 디버그 빌드에서만: WebView CDP 디버깅 허용 (B4 검증용).
        # 릴리스에는 절대 들어가지 않는다.
        app_el.set(f"{{{NS_ANDROID}}}debuggable", "true")
    seen = set()
    for comp in list(app_el):
        n = comp.get(f"{{{NS_ANDROID}}}name")
        if n:
            seen.add((a_name(comp.tag), n))
    for lib in libs:
        if not lib["manifest"]:
            continue
        try:
            lroot = ET.parse(lib["manifest"]).getroot()
        except ET.ParseError:
            continue
        for child in list(lroot):
            tag = a_name(child.tag)
            if tag in ("uses-permission", "uses-permission-sdk-23", "uses-feature", "permission"):
                # 이미 있으면 건너뛰기
                key = ET.tostring(child, encoding="unicode")
                if any(ET.tostring(c, encoding="unicode") == key for c in list(root)):
                    continue
                root.append(child)
            elif tag == "application":
                for comp in list(child):
                    ctag = a_name(comp.tag)
                    if ctag not in ("activity", "activity-alias", "service", "receiver", "provider", "meta-data", "uses-library"):
                        continue
                    n = comp.get(f"{{{NS_ANDROID}}}name")
                    if n and (ctag, n) in seen:
                        continue
                    if n:
                        seen.add((ctag, n))
                    app_el.append(comp)
    # ${applicationId} 치환
    xml = ET.tostring(root, encoding="unicode")
    xml = xml.replace("${applicationId}", APP_ID)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n' + xml)
    print(f"  merged manifest -> {out_path}")


# ---------------------------------------------------------------- 메인
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flavor", choices=["debug", "release"], default="debug")
    ap.add_argument("--skip-aab", action="store_true")
    args = ap.parse_args()
    flavor = args.flavor

    for tool in (AAPT2, D8, ZIPALIGN, APKSIGNER, JAVAC, JAVA, PLATFORM):
        if not os.path.exists(tool):
            raise SystemExit(f"missing tool: {tool}")
    if flavor == "release" and not args.skip_aab:
        if not os.path.exists(BUNDLETOOL):
            os.makedirs(os.path.dirname(BUNDLETOOL), exist_ok=True)
            print("  downloading bundletool 1.18.2 ...")
            run(["curl", "-sL", "--max-time", "300", "-o", BUNDLETOOL,
                 "https://github.com/google/bundletool/releases/download/1.18.2/bundletool-all-1.18.2.jar"])

    work = os.path.join(BUILD, "work")
    outdir = os.path.join(BUILD, flavor)
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work, exist_ok=True)
    os.makedirs(outdir, exist_ok=True)

    app_res = os.path.join(ANDROID_DIR, "app", "src", "main", "res")
    app_manifest = os.path.join(ANDROID_DIR, "app", "src", "main", "AndroidManifest.xml")
    cap_res = os.path.join(CAP_LIB, "res")
    cap_manifest = os.path.join(CAP_LIB, "AndroidManifest.xml")

    # 1. AAR 전개
    print("[1/7] extract AARs")
    libs = extract_aars(work)
    print(f"  {len(libs)} AARs")
    # plain jars — deps-lock.txt가 진실의 원천 (디스크에 남은 구버전 제외)
    plain_jars = []
    with open(os.path.join(APP_DIR, "deps-lock.txt")) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            g, a, v, ext = line.split(":")
            if ext == "jar":
                plain_jars.append(os.path.join(DEPS, g.replace(".", "/"), a, v, f"{a}-{v}.jar"))
    classes_jars = [l["classes"] for l in libs if l["classes"]] + plain_jars
    print(f"  {len(classes_jars)} jars on classpath")

    # 2. 매니페스트 병합 (앱 + Capacitor lib + AAR들)
    print("[2/7] merge manifests")
    cap_lib_entry = {"name": "capacitor-android", "dir": CAP_LIB, "package": "com.getcapacitor.android",
                     "res": cap_res, "manifest": cap_manifest, "classes": None, "assets": None}
    merge_manifests(app_manifest, [cap_lib_entry] + libs, os.path.join(work, "AndroidManifest.xml"),
                    debuggable=(flavor == "debug"))

    # 3. assets 병합 (앱 assets + Capacitor native-bridge.js)
    print("[3/7] merge assets")
    assets_dir = os.path.join(work, "assets")
    shutil.copytree(os.path.join(ANDROID_DIR, "app", "src", "main", "assets"), assets_dir)
    cap_assets = os.path.join(CAP_LIB, "assets")
    for f in os.listdir(cap_assets):
        shutil.copy2(os.path.join(cap_assets, f), os.path.join(assets_dir, f))
    print(f"  assets: {sorted(os.listdir(assets_dir))}")

    # 4. aapt2 compile + link
    print("[4/7] aapt2 compile + link")
    res_zips = []
    res_sources = [("app", app_res), ("capacitor", cap_res)]
    for lib in libs:
        if lib["res"]:
            res_sources.append((lib["name"], lib["res"]))
    for name, rdir in res_sources:
        z = os.path.join(work, f"res-{name}.zip")
        run([AAPT2, "compile", "--dir", rdir, "-o", z])
        res_zips.append(z)
    extra_pkgs = sorted({l["package"] for l in libs if l["package"]} | {"com.getcapacitor.android"})
    link_cmd = [AAPT2, "link", "-o", os.path.join(work, "base.apk"),
                "-I", PLATFORM,
                "--manifest", os.path.join(work, "AndroidManifest.xml"),
                "--java", os.path.join(work, "gen"),
                "--output-text-symbols", os.path.join(work, "symbols"),
                "--auto-add-overlay",
                "--version-code", VERSION_CODE, "--version-name", VERSION_NAME,
                "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
                "-A", assets_dir]
    for z in res_zips:
        link_cmd += ["-R", z]
    for pkg in extra_pkgs:
        link_cmd += ["--extra-packages", pkg]
    run(link_cmd)
    # AAB용 proto-format 링크는 별도 산출물로 만든다. proto 매니페스트는
    # apksigner가 읽지 못하므로 APK에는 클래식 바이너리 XML을 쓴다.
    if flavor == "release" and not args.skip_aab:
        proto_cmd = list(link_cmd)
        proto_cmd[3] = os.path.join(work, "base-proto.apk")
        proto_cmd.append("--proto-format")
        run(proto_cmd)
    print(f"  extra packages: {len(extra_pkgs)}")

    # 5. javac
    print("[5/7] javac")
    sources = []
    for base in (os.path.join(ANDROID_DIR, "app", "src", "main", "java"),
                 os.path.join(CAP_LIB, "java")):
        for r, _d, files in os.walk(base):
            for f in files:
                if f.endswith(".java"):
                    sources.append(os.path.join(r, f))
    gen_dir = os.path.join(work, "gen")
    for r, _d, files in os.walk(gen_dir):
        for f in files:
            if f.endswith(".java"):
                sources.append(os.path.join(r, f))
    print(f"  {len(sources)} java sources")
    with open(os.path.join(work, "sources.txt"), "w") as f:
        f.write("\n".join(sources))
    classes_dir = os.path.join(work, "classes")
    os.makedirs(classes_dir, exist_ok=True)
    cp = os.pathsep.join([PLATFORM] + classes_jars)
    # JDK 12+에서는 -bootclasspath를 -source/-target과 함께 쓸 수 없어
    # --release 21 + android.jar를 -cp에 두는 방식을 쓴다.
    run([JAVAC, "-encoding", "UTF-8", "-nowarn",
         "--release", "21",
         "-cp", cp, "-d", classes_dir,
         "@" + os.path.join(work, "sources.txt")])

    # d8는 디렉토리 입력을 거부하므로 컴파일 결과를 jar로 묶어 넘긴다.
    app_jar = os.path.join(work, "app-classes.jar")
    run([os.path.join(JDK21, "bin", "jar"), "cf", app_jar, "-C", classes_dir, "."])
    # 6. d8 — .class가 없는 메타데이터 전용 jar(stdlib-common, coroutines-core)는 제외
    print("[6/7] d8")
    dex_dir = os.path.join(work, "dex")
    os.makedirs(dex_dir, exist_ok=True)
    dex_inputs = []
    for j in classes_jars:
        with zipfile.ZipFile(j) as z:
            if any(i.filename.endswith(".class") for i in z.infolist()):
                dex_inputs.append(j)
            else:
                print(f"  skip (no classes): {os.path.basename(j)}")
    run([D8, "--release", "--output", dex_dir, "--lib", PLATFORM,
         "--min-api", MIN_SDK, app_jar] + dex_inputs)

    # 7. APK 조립
    print("[7/7] assemble + align + sign")
    apk_unsigned = os.path.join(work, "base.apk")
    dex_files = sorted(f for f in os.listdir(dex_dir) if f.endswith(".dex"))
    with zipfile.ZipFile(apk_unsigned, "a", zipfile.ZIP_DEFLATED) as z:
        for d in dex_files:
            z.write(os.path.join(dex_dir, d), d)
    print(f"  dex: {dex_files}")
    apk_aligned = os.path.join(outdir, f"widdyou-{flavor}-unaligned.apk")
    apk_final = os.path.join(outdir, f"widdyou-{flavor}.apk")
    shutil.copy2(apk_unsigned, apk_aligned)
    run([ZIPALIGN, "-f", "4", apk_aligned, apk_final])
    os.remove(apk_aligned)
    apk_tmp = apk_final + ".tmp"
    if flavor == "debug":
        dbg = os.path.join(ANDROID_DIR, "debug.keystore")
        if not os.path.exists(dbg):
            run([KEYTOOL, "-genkeypair", "-keystore", dbg, "-storepass", "android",
                 "-keypass", "android", "-alias", "androiddebugkey",
                 "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                 "-dname", "CN=Android Debug, O=Android, C=US"])
        run([APKSIGNER, "sign", "--ks", dbg, "--ks-pass", "pass:android",
             "--key-pass", "pass:android", "--ks-key-alias", "androiddebugkey",
             "--out", apk_tmp, apk_final])
    else:
        pwfile = os.path.join(KEYDIR, "keystore-password.txt")
        pw = open(pwfile).read().strip()
        ks = os.path.join(KEYDIR, "widdyou-upload.keystore")
        run([APKSIGNER, "sign", "--ks", ks, "--ks-pass", f"pass:{pw}",
             "--key-pass", f"pass:{pw}", "--ks-key-alias", "widdyou-upload",
             "--out", apk_tmp, apk_final])
    os.replace(apk_tmp, apk_final)
    run([APKSIGNER, "verify", "--verbose", apk_final])
    print(f"\nAPK: {apk_final} ({os.path.getsize(apk_final)} bytes)")

    # AAB (release만) — proto-format 링크 산출물을 모듈로 쓴다.
    if flavor == "release" and not args.skip_aab:
        print("[AAB] build-bundle")
        proto_apk = os.path.join(work, "base-proto.apk")
        with zipfile.ZipFile(proto_apk, "a", zipfile.ZIP_DEFLATED) as z:
            for d in dex_files:
                z.write(os.path.join(dex_dir, d), d)
        mod_dir = os.path.join(work, "module")
        os.makedirs(mod_dir, exist_ok=True)
        with zipfile.ZipFile(proto_apk) as z:
            z.extractall(mod_dir)
        # bundletool 모듈 레이아웃은 APK 레이아웃과 다르다:
        #   manifest/AndroidManifest.xml, dex/*.dex, res/, assets/, resources.pb
        base_zip = os.path.join(work, "base.zip")
        remap = [("AndroidManifest.xml", "manifest/AndroidManifest.xml"),
                 ("classes.dex", "dex/classes.dex"),
                 ("classes2.dex", "dex/classes2.dex"),
                 ("resources.pb", "resources.pb")]
        with zipfile.ZipFile(base_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for r, _d, files in os.walk(mod_dir):
                for f in files:
                    p = os.path.join(r, f)
                    rel = os.path.relpath(p, mod_dir)
                    target = rel
                    for src, dst in remap:
                        if rel == src:
                            target = dst
                            break
                    z.write(p, target)
        aab = os.path.join(BUILD, "release", "widdyou-release.aab")
        run([JAVA, "-jar", BUNDLETOOL, "build-bundle", "--modules", base_zip, "--output", aab])
        pw = open(os.path.join(KEYDIR, "keystore-password.txt")).read().strip()
        run([JARSIGNER, "-keystore", os.path.join(KEYDIR, "widdyou-upload.keystore"),
             "-storepass", pw, "-keypass", pw, aab, "widdyou-upload"])
        run([JAVA, "-jar", BUNDLETOOL, "validate", "--bundle", aab])
        print(f"\nAAB: {aab} ({os.path.getsize(aab)} bytes)")


if __name__ == "__main__":
    main()

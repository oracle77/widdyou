#!/usr/bin/env bash
# sync-web.sh — Widdyou 웹 에셋 -> Capacitor www/ 동기화 (재현 가능, 수동 복사 금지)
# 사용법: ./scripts/sync-web.sh [--sync-android]
#   www/를 루트 index.html + fonts/ 로부터 재생성한 뒤 `npx cap sync`를 돌린다.
#   --sync-android 를 주면 android 플랫폼까지 동기화한다.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
WEB_DIR="$(cd "$APP_DIR/.." && pwd)"   # ~/workspace/widdyou
WWW_DIR="$APP_DIR/www"

echo "[sync-web] source : $WEB_DIR"
echo "[sync-web] target : $WWW_DIR"

# 1. www/ 재생성 (오래된 파일이 남지 않게 통째로 지우고 다시 복사)
rm -rf "$WWW_DIR"
mkdir -p "$WWW_DIR"

# 2. 웹앱 루트 파일 복사 — index.html + fonts/ 만이 웹 에셋이다.
#    (웹앱 코드 자체는 여기서 건드리지 않는다. 읽기 전용 복사.)
cp "$WEB_DIR/index.html" "$WWW_DIR/index.html"
cp -r "$WEB_DIR/fonts" "$WWW_DIR/fonts"

# 3. 무결성 확인: 행 수·용량이 원본과 일치해야 한다.
SRC_LINES="$(wc -l < "$WEB_DIR/index.html")"
DST_LINES="$(wc -l < "$WWW_DIR/index.html")"
[ "$SRC_LINES" = "$DST_LINES" ] || { echo "[sync-web] ERROR: index.html line count mismatch ($SRC_LINES vs $DST_LINES)"; exit 1; }
echo "[sync-web] index.html lines=$DST_LINES size=$(du -h "$WWW_DIR/index.html" | cut -f1)"
echo "[sync-web] fonts: $(find "$WWW_DIR/fonts" -type f | wc -l) files"

# 4. Capacitor 동기화
cd "$APP_DIR"
if [ "${1:-}" = "--sync-android" ]; then
  npx cap sync android
else
  npx cap sync
fi
echo "[sync-web] done."

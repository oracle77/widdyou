#!/usr/bin/env bash
# android-env.sh — Widdyou Android 빌드용 환경변수 (source 해서 사용)
#   source scripts/android-env.sh
# JDK 17 (Temurin) + Android SDK는 사용자 홈 아래에 설치됨 (sudo 불필요).
#
# 중요 (2026-11-29 실측): 이 VM 샌드박스에서는 Java 프로세스의 TCP 연결이
# 차단된다. raw Socket·HttpURLConnection 모두 샌드박스 정책 문구를 받고
# 끊긴다 (curl·Python은 정상). 따라서 sdkmanager·Gradle의 네트워크는
# 이 VM에서 동작하지 않으며, SDK 패키지·Maven 의존성은 curl로 직접 받아
# 수동으로 설치해야 한다. 프록시 JVM 옵션은 무의미하므로 넣지 않는다.
# JAVA_TOOL_OPTIONS는 JVM이 stdout에 그대로 노출하므로 비밀번호 유출
# 위험이 있어 사용하지 않는다.
export JAVA_HOME="$HOME/Android/jdk17"
export ANDROID_HOME="$HOME/Android/sdk"
export ANDROID_SDK_ROOT="$HOME/Android/sdk"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/build-tools/36.0.0:$PATH"

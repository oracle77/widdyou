# iOS 서명 빌드로 전환하기 — 사용자 몫 체크리스트

> 현재 상태: `.github/workflows/ios-build.yml`은 **서명 없는 빌드 검증만** 한다
> (시뮬레이터 + 기기 슬라이스 컴파일 확인). 만든 `.app`은 실기기에 설치할 수 없다.
> TestFlight / App Store 제출용 서명 빌드로 바꾸려면 아래 항목이 필요하다.
> 인증서·프로파일·API 키는 **절대 레포에 커밋하지 않는다** — GitHub repo Secrets에만 넣는다.

## 0. 전제

- 번들 ID: `com.widdyou.app` (이미 Xcode 프로젝트에 설정됨, 변경 금지)
- 앱 표시 이름: `Widdyou`, 버전: `1.0 (build 1)` — 제출 때마다 build 번호를 올려야 한다
- Apple Developer Program 연 $99: **아파트미 앱 때문에 이미 지불 중이라 위디유 iOS는 추가 비용 $0**
  (같은 Apple ID의 멤버십으로 이 앱을 추가하면 됨. 멤버십이 다른 Apple ID라면 그 ID를 쓸 것)

## 1. 사용자가 직접 해야 할 일 (에이전트는 할 수 없음 — Apple ID 로그인 + 2FA 필요)

1. [Apple Developer](https://developer.apple.com) 로그인 → **Certificates, Identifiers & Profiles**
   → Identifiers → App ID `com.widdyou.app`가 있는지 확인 (없으면 생성, Capabilities는 기본값 그대로)
2. [App Store Connect](https://appstoreconnect.apple.com) → **내 앱 → + → 신규 앱**
   - 플랫폼 iOS, 이름 `Widdyou`, 기본 언어 한국어, 번들 ID `com.widdyou.app`, SKU 임의(예: `widdyou-ios-001`)
3. 서명 방식 둘 중 하나를 선택한다 (권장: **A. API 키 방식** — 인증서 만료 관리가 없음)

### A. API 키 방식 (권장 — 자동 서명)

1. App Store Connect → 사용자 및 액세스 → **통합 → 팀 키 → +**
   - 이름 예: `Widdyou CI`, 액세스: `App Manager` 이상
   - **Key ID**와 **Issuer ID**를 메모하고, `.p8` 파일을 **지금 한 번만** 다운로드한다
     (Apple은 .p8을 다시 보여주지 않는다. 잃어버리면 키를 폐기하고 새로 만든다)
2. Apple ID의 **Team ID** 확인: Developer → Membership → Team ID (10자리 영숫자)

### B. 수동 인증서 방식 (A가 안 될 때만)

1. Mac의 키체인 접근 → 인증서 지원 → 인증 기관에서 인증서 요청 → CSR 저장
2. Developer → Certificates → + → **Apple Distribution** → CSR 업로드 → `.cer` 다운로드
   → 키체인에 넣어 개인키와 함께 `.p12`로 내보내기 (비밀번호 설정)
3. Developer → Profiles → + → **App Store** → App ID `com.widdyou.app` 선택
   → 위 Distribution 인증서 선택 → `.mobileprovision` 다운로드

## 2. GitHub repo Secrets 등록 (레포 Settings → Secrets and variables → Actions)

| Secret 이름 | 값 | 비고 |
|---|---|---|
| `APPLE_TEAM_ID` | Team ID (10자리) | A·B 공통 |
| `APP_STORE_CONNECT_API_KEY_ID` | Key ID | A 전용 |
| `APP_STORE_CONNECT_API_ISSUER_ID` | Issuer ID | A 전용 |
| `APP_STORE_CONNECT_API_KEY_BASE64` | `.p8` 파일 전체를 base64로 인코딩한 값 | A 전용 (`base64 -i AuthKey_XXXX.p8`) |
| `IOS_DISTRIBUTION_CERT_P12_BASE64` | `.p12`를 base64로 인코딩한 값 | B 전용 |
| `IOS_DISTRIBUTION_CERT_PASSWORD` | .p12 내보내기 비밀번호 | B 전용 |
| `IOS_PROVISIONING_PROFILE_BASE64` | `.mobileprovision`을 base64로 인코딩한 값 | B 전용 |

## 3. 워크플로 변경 사항 (Secrets 등록 후 에이전트가 수정 — 사용자가 할 일 아님)

1. `CODE_SIGNING_ALLOWED=NO` 빌드 단계를 아래로 교체:
   - `xcodebuild archive -project app/ios/App/App.xcodeproj -scheme App -sdk iphoneos
     -archivePath build/Widdyou.xcarchive
     -authenticationKeyPath /tmp/AuthKey.p8 -authenticationKeyID $KEY_ID
     -authenticationKeyIssuerID $ISSUER_ID`
     (자동 서명: `DEVELOPMENT_TEAM=$APPLE_TEAM_ID`, `CODE_SIGN_STYLE=Automatic`)
   - 또는 B 방식: 임시 키체인에 .p12 설치 + 프로파일을 `~/Library/MobileDevice/Provisioning Profiles/`에 복사 후
     `xcodebuild archive … CODE_SIGN_STYLE=Manual PROVISIONING_PROFILE_SPECIFIER=…`
2. Export: `ExportOptions.plist` (`method: app-store-connect`, `teamID`, `uploadBitcode: false`)로
   `xcodebuild -exportArchive -archivePath build/Widdyou.xcarchive -exportPath build/ipa`
3. 업로드: `xcrun altool --upload-app -f build/ipa/Widdyou.ipa -t ios --apiKey $KEY_ID --apiIssuer $ISSUER_ID`
   (또는 `fastlane deliver` — 별도 설정 필요)
4. 내부 테스터 TestFlight는 심사 없이 바로 배포 가능, 외부 테스터는 Beta App Review 필요.

## 4. 제출 전 확인 사항

- App Store 개인정보 보호 라벨: 현재 앱은 **기기 내 저장만 하고 서버 전송·수집이 없음**
  (인앱 방침 카드 7항과 일치). AdMob을 붙이는 시점에 라벨을 다시 밝혀야 한다.
- 스크린샷: 스토어 제출용은 6.5" (1284×2778) + 5.5" (1242×2208) 필수.
  이 레포의 `phase2/screenshots/`는 390×844(9:16) 미리보기용이며 제출용 규격이 아니다.
- 아이콘: `app/ios/App/App/Assets.xcassets/AppIcon.appiconset/`에 1024 마스터 포함 전 사이즈 준비됨.

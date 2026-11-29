import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.widdyou.app',
  appName: 'Widdyou',
  webDir: 'www',
  // Single static HTML app, no server. All data stays on-device
  // (localStorage `pogeun-dungji-*` + IndexedDB `pogeun-dungji-media`).
  // Do NOT change the storage key spelling.
  server: {
    // No remote server; bundled www/ only. androidScheme defaults to https,
    // which keeps WebView storage (localStorage/IndexedDB) working the same
    // as a secure origin.
    androidScheme: 'https',
  },
  android: {
    // Keep the WebView on the bundled origin; mixed content not needed.
    allowMixedContent: false,
  },
};

export default config;

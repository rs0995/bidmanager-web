import { useEffect, useRef } from 'react';
import { AppState } from 'react-native';
import type { NavigationContainerRef } from '@react-navigation/native';
import { push, PushPayload } from '../platform';
import type { RootStackParamList } from '../app/navigation/types';
import { useSession } from './session';

// Captcha pushes for server-side jobs (API_CHANGES §19).
// - Once connected, asks for notification permission (iOS shows its prompt once), gets the
//   APNs token and registers it with the server (again on every launch / server change:
//   that refreshes the token and resets the server's badge count).
// - The app badge follows the number of captchas waiting.
// - Tapping a captcha push opens the Captchas screen, also when the tap launched the app.

const APNS_ENV: 'production' | 'development' = __DEV__ ? 'development' : 'production';

const isCaptcha = (p: PushPayload | null | undefined) => !!p && p.thread === 'captcha';

export function usePushNotifications(
  navRef: React.RefObject<NavigationContainerRef<RootStackParamList> | null>,
) {
  const { api, base, adminKey, status, pendingCaptchas } = useSession();
  const registeredFor = useRef('');

  // Register this phone with the connected server.
  useEffect(() => {
    if (!push.available || status !== 'connected' || !adminKey) return;
    let cancelled = false;
    const send = (token: string) => {
      const key = `${base}|${adminKey}|${token}`;
      if (cancelled || registeredFor.current === key) return;
      registeredFor.current = key;
      api.registerPush(token, APNS_ENV).catch(() => {
        registeredFor.current = ''; // retry on the next change / launch
      });
    };
    const off = push.onToken(send);
    (async () => {
      const granted = await push.requestPermission();
      if (!granted || cancelled) return;
      const existing = await push.getToken();
      if (existing) send(existing);
      else push.register();
    })();
    return () => {
      cancelled = true;
      off();
    };
  }, [api, base, adminKey, status]);

  // Badge = captchas waiting (the server's per-push +1 is corrected as soon as the app runs).
  useEffect(() => {
    push.setBadge(pendingCaptchas);
  }, [pendingCaptchas]);
  useEffect(() => {
    const sub = AppState.addEventListener('change', s => {
      if (s === 'active') push.setBadge(pendingCaptchas);
    });
    return () => sub.remove();
  }, [pendingCaptchas]);

  // Tap → Captchas.
  useEffect(() => {
    const open = (p: PushPayload | null | undefined) => {
      if (!isCaptcha(p)) return;
      const go = () => navRef.current?.navigate('Captchas');
      if (navRef.current?.isReady()) go();
      else setTimeout(go, 500);
    };
    push.getInitialOpen().then(open).catch(() => {});
    return push.onOpened(open);
  }, [navRef]);
}

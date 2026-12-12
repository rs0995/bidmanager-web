import { NativeEventEmitter, NativeModules } from 'react-native';

// The native push module (ios/BMServerPush, a copy of Bidwise's BidwisePush). Absent in the
// browser preview and in tests, where every call quietly does nothing.

export type PushPermission = 'granted' | 'denied' | 'undetermined';

/** A notification's custom fields plus `thread` ("captcha" for captcha pushes). */
export type PushPayload = {
  thread?: string;
  title?: string;
  body?: string;
  captchaId?: string;
};

type Native = {
  requestPermission(): Promise<boolean>;
  getPermissionStatus(): Promise<PushPermission>;
  register(): void;
  getToken(): Promise<string | null>;
  getInitialOpen(): Promise<PushPayload | null>;
  setBadge(count: number): void;
};

const native = NativeModules.BMServerPush as Native | undefined;
const emitter = native ? new NativeEventEmitter(NativeModules.BMServerPush) : null;

type Off = () => void;
const listen = <T>(event: string, fn: (body: T) => void): Off => {
  if (!emitter) return () => {};
  const sub = emitter.addListener(event, fn as (body: unknown) => void);
  return () => sub.remove();
};

export const push = {
  available: Boolean(native),
  requestPermission: async () => (native ? native.requestPermission() : false),
  getPermission: async (): Promise<PushPermission> =>
    native ? native.getPermissionStatus() : 'undetermined',
  /** Asks APNs for the device token; it arrives through onToken. */
  register: () => native?.register(),
  getToken: async () => (native ? native.getToken() : null),
  /** The tap that launched the app (once), if any. */
  getInitialOpen: async () => (native ? native.getInitialOpen() : null),
  setBadge: (count: number) => native?.setBadge(count),
  onToken: (fn: (token: string) => void) =>
    listen<{ token: string }>('token', e => fn(e.token)),
  onRegistrationError: (fn: (message: string) => void) =>
    listen<{ message: string }>('registrationError', e => fn(e.message)),
  /** The user tapped a notification while the app was running. */
  onOpened: (fn: (p: PushPayload) => void) => listen('opened', fn),
};

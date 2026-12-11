import type { PushPayload, PushPermission } from './push';

export type { PushPayload, PushPermission } from './push';

const noop = () => () => {};

// The browser preview has no APNs: everything is a no-op.
export const push = {
  available: false,
  requestPermission: async () => false,
  getPermission: async (): Promise<PushPermission> => 'undetermined',
  register: () => {},
  getToken: async (): Promise<string | null> => null,
  getInitialOpen: async (): Promise<PushPayload | null> => null,
  setBadge: (_count: number) => {},
  onToken: (_fn: (token: string) => void) => noop(),
  onRegistrationError: (_fn: (message: string) => void) => noop(),
  onOpened: (_fn: (p: PushPayload) => void) => noop(),
};

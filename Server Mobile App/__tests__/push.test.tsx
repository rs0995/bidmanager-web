/**
 * @format
 * Captcha pushes for server-side jobs: register with the server, badge, tap -> Captchas.
 */

import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

const listeners: Record<string, (p: any) => void> = {};
const mockPush = {
  available: true,
  requestPermission: jest.fn(async () => true),
  getToken: jest.fn(async (): Promise<string | null> => null),
  register: jest.fn(() => listeners.token?.('abcd1234')),
  getInitialOpen: jest.fn(async (): Promise<any> => null),
  setBadge: jest.fn(),
  onToken: (fn: (t: string) => void) => {
    listeners.token = fn;
    return () => delete listeners.token;
  },
  onOpened: (fn: (p: any) => void) => {
    listeners.opened = fn;
    return () => delete listeners.opened;
  },
};
jest.mock('../src/platform', () => ({ push: mockPush }));

const mockApi = { registerPush: jest.fn(async () => ({ ok: true, devices: 1 })) };
let mockSession: any;
jest.mock('../src/state/session', () => ({ useSession: () => mockSession }));

// After the mocks above: an import would be hoisted ahead of them.
const { usePushNotifications } = require('../src/state/pushNotifications');

function Probe({ navRef }: { navRef: any }) {
  usePushNotifications(navRef);
  return null;
}

const flush = () => ReactTestRenderer.act(() => new Promise<void>(r => setTimeout(r, 0)));

beforeEach(() => {
  jest.clearAllMocks();
  mockSession = { api: mockApi, base: 'https://srv', adminKey: 'k', status: 'connected', pendingCaptchas: 2 };
});

test('registers the APNs token with the connected server and sets the badge', async () => {
  const navRef = { current: { isReady: () => true, navigate: jest.fn() } };
  let tree: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(() => {
    tree = ReactTestRenderer.create(<Probe navRef={navRef} />);
  });
  await flush();
  expect(mockPush.requestPermission).toHaveBeenCalled();
  expect(mockApi.registerPush).toHaveBeenCalledTimes(1);
  expect(mockApi.registerPush).toHaveBeenCalledWith('abcd1234', 'development');
  expect(mockPush.setBadge).toHaveBeenCalledWith(2);
  await ReactTestRenderer.act(() => tree!.unmount());
});

test('does nothing until connected', async () => {
  mockSession.status = 'checking';
  let tree: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(() => {
    tree = ReactTestRenderer.create(<Probe navRef={{ current: null }} />);
  });
  await flush();
  expect(mockApi.registerPush).not.toHaveBeenCalled();
  await ReactTestRenderer.act(() => tree!.unmount());
});

test('a captcha tap opens Captchas, other taps do not; a launch tap is handled too', async () => {
  mockPush.getInitialOpen.mockResolvedValueOnce({ thread: 'captcha', captchaId: 'c1' });
  const navigate = jest.fn();
  const navRef = { current: { isReady: () => true, navigate } };
  let tree: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(() => {
    tree = ReactTestRenderer.create(<Probe navRef={navRef} />);
  });
  await flush();
  expect(navigate).toHaveBeenCalledWith('Captchas');
  navigate.mockClear();
  await ReactTestRenderer.act(() => listeners.opened({ thread: 'tender' }));
  expect(navigate).not.toHaveBeenCalled();
  await ReactTestRenderer.act(() => listeners.opened({ thread: 'captcha' }));
  expect(navigate).toHaveBeenCalledWith('Captchas');
  await ReactTestRenderer.act(() => tree!.unmount());
});

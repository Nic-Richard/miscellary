import { jest } from '@jest/globals';
import type * as React from 'react';
import type * as Fake from './fakeServer';

jest.mock('@/lib/api', () => {
  const { server } = jest.requireActual<typeof Fake>('./fakeServer');
  return {
    apiFetch: (path: string, options?: object) => server.fetch(path, options),
    ApiRequestError: class ApiRequestError extends Error {},
  };
});

jest.mock('@/lib/auth', () => {
  const { session } = jest.requireActual<typeof Fake>('./fakeServer');
  return { useAuth: () => session };
});

jest.mock('@/lib/membership', () => ({
  useMembership: () => ({ enabled: true, supporter: false, tickets: 0 }),
}));

jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual<typeof React>('react');
  return {
    Stack: { Screen: () => null },
    router: { push: jest.fn(), back: jest.fn(), replace: jest.fn() },
    useFocusEffect: (effect: () => void | (() => void)) => useEffect(effect, [effect]),
  };
});

jest.mock(
  'react-native-safe-area-context',
  () =>
    jest.requireActual<{ default: unknown }>('react-native-safe-area-context/jest/mock').default,
);

jest.mock('@/components/SharedSurface', () => () => null);

import { act } from '@testing-library/react-native';

interface Request {
  method: string;
  path: string;
  body: unknown;
  resolve: (data: unknown) => void;
  reject: (error: Error) => void;
}

type Answer = (body: unknown, path: string) => unknown;

/**
 * Stands in for apiFetch. Requests wait until a test answers them, so a test
 * can choose which response lands first; routes answer the uninteresting ones.
 */
export function createServer() {
  const waiting: Request[] = [];
  const routes: { method: string; pattern: RegExp; answer: Answer }[] = [];
  const log: { method: string; path: string; body: unknown }[] = [];

  function matches(request: { method: string; path: string }, method: string, pattern: RegExp) {
    return request.method === method && pattern.test(request.path);
  }

  return {
    log,
    reset() {
      waiting.length = 0;
      routes.length = 0;
      log.length = 0;
    },
    route(method: string, pattern: RegExp, answer: Answer) {
      routes.unshift({ method, pattern, answer });
    },
    fetch(path: string, options: { method?: string; body?: unknown; signal?: AbortSignal } = {}) {
      const method = options.method ?? 'GET';
      log.push({ method, path, body: options.body });
      const route = routes.find((item) => matches({ method, path }, item.method, item.pattern));
      if (route) return Promise.resolve(route.answer(options.body, path));
      return new Promise((resolve, reject) => {
        const request = { method, path, body: options.body, resolve, reject };
        waiting.push(request);
        options.signal?.addEventListener('abort', () => {
          const index = waiting.indexOf(request);
          if (index >= 0) waiting.splice(index, 1);
          reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
        });
      });
    },
    pending(method: string, pattern: RegExp) {
      return waiting.filter((request) => matches(request, method, pattern));
    },
    async answer(method: string, pattern: RegExp, data: unknown) {
      const index = waiting.findIndex((request) => matches(request, method, pattern));
      if (index < 0) {
        const open = waiting.map((request) => `${request.method} ${request.path}`).join(', ');
        throw new Error(`No waiting ${method} ${pattern} (waiting: ${open || 'nothing'})`);
      }
      const [request] = waiting.splice(index, 1);
      await act(async () => {
        request!.resolve(
          typeof data === 'function' ? (data as Answer)(request!.body, request!.path) : data,
        );
      });
    },
    async fail(method: string, pattern: RegExp, message = 'Server error') {
      const index = waiting.findIndex((request) => matches(request, method, pattern));
      if (index < 0) throw new Error(`No waiting ${method} ${pattern}`);
      const [request] = waiting.splice(index, 1);
      await act(async () => {
        request!.reject(new Error(message));
      });
    },
  };
}

export const server = createServer();

export const session: {
  user: { id: string; theme?: string; profile: { username: string } } | null;
} = {
  user: null,
};

/** Calls to the server. The session lives in an HttpOnly cookie, so scripts never see it.
 *  Nothing about accounts is kept in browser storage. */

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public body: Record<string, any> = {},
  ) {
    super(message);
  }
}

let csrf = '';
let onSignedOut = () => {};
export const setSignedOut = (f: () => void) => { onSignedOut = f; };

type Options = { method?: string; json?: unknown; form?: FormData; background?: boolean; headers?: Record<string, string> };

async function send(path: string, { method = 'GET', json, form, background, headers = {} }: Options = {}) {
  let response: Response;
  try {
    response = await fetch('/api/v1' + path, {
      method,
      credentials: 'same-origin',
      headers: {
        ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(method !== 'GET' ? { 'X-CSRF-Token': csrf } : {}),
        ...(background ? { 'X-Background': '1' } : {}),
        ...headers,
      },
      body: form ?? (json !== undefined ? JSON.stringify(json) : undefined),
    });
  } catch {
    throw new ApiError(0, 'offline', 'Can’t reach the server. Check your connection and try again.');
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (body.code === 'signed_out' && path !== '/auth/me') onSignedOut();
    throw new ApiError(response.status, body.code ?? 'error', body.message ?? 'Something went wrong. Try again.', body);
  }
  return response;
}

export async function api<T = any>(path: string, options?: Options): Promise<T> {
  const response = await send(path, options);
  if (response.status === 204) return undefined as T;
  const body = await response.json();
  if (body && typeof body === 'object' && 'csrf' in body) csrf = body.csrf;
  return body;
}

export const post = <T = any>(path: string, json: unknown = {}) => api<T>(path, { method: 'POST', json });

export async function getBlob(path: string): Promise<Blob> {
  return (await send(path)).blob();
}

/** Upload with progress, which fetch can't report. */
export function upload(file: File, onProgress: (percent: number) => void, signal: AbortSignal): Promise<{ id: string }> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest(), form = new FormData();
    form.append('file', file);
    x.open('POST', '/api/v1/uploads');
    x.setRequestHeader('X-CSRF-Token', csrf);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 99));
    x.onload = () => {
      let body: any = {};
      try { body = JSON.parse(x.responseText); } catch { /* Not JSON, such as a proxy error page. */ }
      if (x.status === 201) resolve(body);
      else {
        if (body.code === 'signed_out') onSignedOut();
        reject(new ApiError(x.status, body.code ?? 'error', body.message ?? 'The upload didn’t finish. Remove the file and try again.'));
      }
    };
    x.onerror = () => reject(new ApiError(0, 'offline', 'The upload didn’t finish. Remove the file and try again.'));
    x.onabort = () => reject(new ApiError(0, 'stopped', 'The upload was stopped.'));
    signal.addEventListener('abort', () => x.abort());
    x.send(form);
  });
}

export function query(values: Record<string, unknown>): string {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (Array.isArray(value)) value.forEach((v) => q.append(key, String(v)));
    else if (value !== undefined && value !== null && value !== '') q.set(key, String(value));
  }
  return q.size ? '?' + q : '';
}

export function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

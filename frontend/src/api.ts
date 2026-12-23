export type Obj = Record<string, any>;
export type Run = (name: string, action: () => Promise<any>, success?: string) => Promise<any>;
export type PanelProps = {state: Obj, run: Run, busy: string};

let token = '';
export const setToken = (value: string) => {token = value;};
export const hasToken = () => !!token;

export async function api(path: string, method = 'GET', body?: unknown, retry = true): Promise<any> {
  const form = body instanceof FormData;
  const r = await fetch('/api' + path, {
    method,
    headers: {...(!form && body !== undefined ? {'Content-Type': 'application/json'} : {}), 'X-Workspace-Token': token},
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
  });
  if (r.status === 401 && retry && path !== '/bootstrap') {
    // The server was restarted and issued a new token: fetch it and retry once instead of failing.
    const b = await (await fetch('/api/bootstrap')).json();
    token = b.token;
    return api(path, method, body, false);
  }
  if (!r.ok) {
    let message = r.statusText;
    try {const b = await r.json(); message = typeof b.detail === 'string' ? b.detail : JSON.stringify(b.detail);} catch {}
    throw new Error(message);
  }
  return r.json();
}

export const labels: Obj = {
  new: 'Queued', preparing: 'Preparing', needs_attention: 'Needs attention', ready: 'Ready to review',
  approved: 'Approved', submitting: 'Submitting', submitted: 'Submitted', uncertain: 'Check outcome', applied: 'Applied', saved: 'To apply', advised: 'Advised', rejected: 'Rejected', offer: 'Offer', interview: 'Interview', withdrawn: 'Withdrawn',
  pending: 'Pending referral', not_sought: 'Not sought', received: 'Referral received', proceed_without: 'Proceed without referral',
};
/** An application you sent, wherever it stands now. */
export const SENT = ['applied', 'submitted', 'interview', 'offer', 'rejected', 'withdrawn'];
export const initials = (name: string) => (name || '?').split(/[ .-]+/).filter(Boolean).slice(0, 2).map(x => x[0]).join('').toUpperCase();
// A bare date (2026-12-17) is a calendar day, not midnight UTC, which would show as the day before in the US.
export const date = (value: string) => value ? new Date(value.length === 10 ? value + 'T12:00:00' : value).toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) : '—';
export const ago = (value: string) => {
  const s = (Date.now() - new Date(value).getTime()) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
};
export const pad = (n: number) => n.toString().padStart(2, '0');

/** A job added from its description alone has no page to open. */
export const webLink = (url?: string) => /^https?:/i.test(url || '');

/** A search matches the company or title, or the posting's number: "12" or "#12". */
export const matches = (j: Obj, query: string) => {
  const q = query.trim().toLowerCase(), n = q.match(/^#?(\d+)$/);
  return (n ? j.number === +n[1] : false) || (!q.startsWith('#') && `${j.company} ${j.title}`.toLowerCase().includes(q));
};

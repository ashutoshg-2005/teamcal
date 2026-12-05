export type Me = { email: string; name: string; color: string; picture?: string; has_api_key: boolean };
export type Person = { email: string; name: string; color: string };
export type CalEvent = {
  id: string; title: string; description: string; start: string; end: string; all_day: boolean;
  timezone: string; owner_email: string; owner_name: string; color: string; overlaps: string[];
};
export type Slot = { start: string; end: string; label: string };
export type Conflict = {
  detail: string;
  conflicts: { id: string; title: string; owner_name: string; owner_email: string; label: string }[];
  suggestions: Slot[];
};

export class ApiError extends Error {
  constructor(public status: number, public body: Record<string, unknown>) {
    super(String(body.detail ?? `Request failed (${status})`));
  }
}

/** Calls the FastAPI backend through the same-origin /api rewrite (see next.config.ts). */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => ({})));
  return (r.status === 204 ? undefined : await r.json()) as T;
}

export const browserTz = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Wall-clock "YYYY-MM-DDTHH:mm" of an instant in an IANA zone (value for <input type="datetime-local">). */
export function wallTime(instant: string | Date, tz: string): string {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(instant)).map((x) => [x.type, x.value]),
  );
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

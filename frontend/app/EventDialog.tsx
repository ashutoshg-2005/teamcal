"use client";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, wallTime, type CalEvent, type Conflict, type Slot } from "./api";

export type Draft = {
  id?: string; title: string; start: string; end: string; timezone: string; description: string;
  owner_name?: string;
};

const ZONES = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];

// Chrome's supportedValuesOf lists legacy names (Asia/Calcutta, not Asia/Kolkata), so ask Intl directly.
function validZone(tz: string) {
  try {
    new Intl.DateTimeFormat("en", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

export default function EventDialog({ draft, onClose, onSaved }: {
  draft: Draft; onClose: () => void; onSaved: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [form, setForm] = useState(draft);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const editing = Boolean(draft.id);

  useEffect(() => {
    ref.current?.showModal();
  }, []);

  const set = (k: keyof Draft) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    setForm({ ...form, [k]: e.target.value });
    setConflict(null);
  };

  async function save(values: Draft) {
    setBusy(true);
    setError("");
    setConflict(null);
    const body = JSON.stringify({
      title: values.title, start: values.start, end: values.end,
      timezone: values.timezone, description: values.description,
    });
    try {
      await (editing
        ? api<CalEvent>(`/events/${encodeURIComponent(values.id!)}`, { method: "PATCH", body })
        : api<CalEvent>("/events", { method: "POST", body }));
      onSaved();
      ref.current?.close();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(e.body as unknown as Conflict);
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function pick(slot: Slot) {
    const next = { ...form, start: wallTime(slot.start, form.timezone), end: wallTime(slot.end, form.timezone) };
    setForm(next);
    void save(next); // one click books the suggested slot
  }

  async function remove() {
    if (!confirm(`Delete "${form.title}"?`)) return;
    setBusy(true);
    try {
      await api(`/events/${encodeURIComponent(form.id!)}`, { method: "DELETE" });
      onSaved();
      ref.current?.close();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <dialog ref={ref} aria-labelledby="dlg-title" onClose={onClose} className="event-dialog">
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          if (form.end <= form.start) {
            setError("End time must be after the start time.");
            return;
          }
          if (!validZone(form.timezone)) {
            setError("Pick a time zone from the list, e.g. Asia/Kolkata.");
            return;
          }
          void save(form);
        }}
      >
        <h1 id="dlg-title">{editing ? "Edit event" : "New event"}</h1>
        {editing && form.owner_name && <p className="muted">Booked by {form.owner_name}</p>}

        <div className="field">
          <label htmlFor="title">Title <span aria-hidden="true">*</span></label>
          <input id="title" name="title" required maxLength={200} value={form.title} onChange={set("title")} autoFocus />
        </div>
        <div className="row">
          <div className="field">
            <label htmlFor="start">Start <span aria-hidden="true">*</span></label>
            <input id="start" name="start" type="datetime-local" required value={form.start} onChange={set("start")} />
          </div>
          <div className="field">
            <label htmlFor="end">End <span aria-hidden="true">*</span></label>
            <input id="end" name="end" type="datetime-local" required value={form.end} onChange={set("end")} />
          </div>
        </div>
        <div className="field">
          <label htmlFor="tz">Time zone <span aria-hidden="true">*</span></label>
          <input id="tz" name="timezone" list="zones" required value={form.timezone} onChange={set("timezone")}
            autoComplete="off" autoCorrect="off" autoCapitalize="none" spellCheck={false} />
          <datalist id="zones">{ZONES.map((z) => <option key={z} value={z} />)}</datalist>
        </div>
        <div className="field">
          <label htmlFor="desc">Description</label>
          <textarea id="desc" name="description" rows={3} maxLength={4000} value={form.description} onChange={set("description")} />
        </div>

        <div aria-live="polite">
          {conflict && (
            <div className="conflict" role="alert">
              <strong>⚠ Scheduling conflict</strong>
              <ul>
                {conflict.conflicts.map((c) => (
                  <li key={c.id}><b>{c.owner_name}</b> already booked “{c.title}” · {c.label}</li>
                ))}
              </ul>
              {conflict.suggestions.length ? (
                <>
                  <p>Free alternatives the same day (9 AM–6 PM):</p>
                  <div className="suggestions">
                    {conflict.suggestions.map((s) => (
                      <button type="button" key={s.start} onClick={() => pick(s)} disabled={busy}>{s.label}</button>
                    ))}
                  </div>
                </>
              ) : (
                <p>No free slot of this length is left between 9 AM and 6 PM that day.</p>
              )}
            </div>
          )}
          {error && <p className="error" role="alert">{error}</p>}
        </div>

        <div className="actions">
          {editing && <button type="button" className="danger" onClick={remove} disabled={busy}>Delete</button>}
          <span className="spacer" />
          <button type="button" onClick={() => ref.current?.close()}>Cancel</button>
          <button type="submit" className="primary" disabled={busy}>{busy ? "Saving…" : editing ? "Save changes" : "Book event"}</button>
        </div>
      </form>
    </dialog>
  );
}

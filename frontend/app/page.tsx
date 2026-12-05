"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import FullCalendar from "@fullcalendar/react";
import timeGridPlugin from "@fullcalendar/timegrid";
import interactionPlugin from "@fullcalendar/interaction";
import type { DateSelectArg, EventClickArg, EventContentArg, EventInput, EventSourceFuncArg } from "@fullcalendar/core";
import EventDialog, { type Draft } from "./EventDialog";
import { api, ApiError, browserTz, wallTime, type CalEvent, type Me, type Person } from "./api";

const POLL_MS = 5000;

const toInput = (e: CalEvent): EventInput => ({
  id: e.id, title: e.title, start: e.start, end: e.end, allDay: e.all_day,
  backgroundColor: e.color, borderColor: e.overlaps.length ? "#b91c1c" : e.color,
  classNames: e.overlaps.length ? ["overlapping"] : [], extendedProps: e,
});

function EventChip({ event, timeText }: EventContentArg) {
  const e = event.extendedProps as CalEvent;
  return (
    <div className="chip">
      <b>{event.title}</b>
      <span>{timeText} · {e.owner_name}{e.overlaps.length ? " · ⚠ overlap" : ""}</span>
    </div>
  );
}

export default function Home() {
  const [me, setMe] = useState<Me | null | undefined>(undefined); // undefined while loading
  const [people, setPeople] = useState<Person[]>([]);
  const [synced, setSynced] = useState<Date | null>(null);
  const [syncError, setSyncError] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loginError, setLoginError] = useState<string | null>(null);
  const cal = useRef<FullCalendar>(null);

  useEffect(() => {
    setLoginError(new URLSearchParams(location.search).get("error"));
    api<Me>("/me").then(setMe, () => setMe(null));
  }, []);

  const loadPeople = useCallback(() => api<Person[]>("/users").then(setPeople, () => {}), []);
  const refresh = useCallback(() => {
    cal.current?.getApi().refetchEvents();
    void loadPeople();
  }, [loadPeople]);

  useEffect(() => {
    if (!me) return;
    void loadPeople();
    // Poll while the tab is visible so changes made in Claude or calendar.google.com show up on their own.
    const tick = () => document.visibilityState === "visible" && cal.current?.getApi().refetchEvents();
    const id = setInterval(tick, POLL_MS);
    document.addEventListener("visibilitychange", tick);
    window.addEventListener("focus", tick);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", tick);
      window.removeEventListener("focus", tick);
    };
  }, [me, loadPeople]);

  const source = useCallback(async (info: EventSourceFuncArg) => {
    const qs = new URLSearchParams({ start: info.start.toISOString(), end: info.end.toISOString() });
    try {
      const events = await api<CalEvent[]>(`/events?${qs}`);
      setSynced(new Date());
      setSyncError("");
      return events.map(toInput);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      setSyncError(e instanceof Error ? e.message : "Sync failed");
      throw e;
    }
  }, []);

  const tz = browserTz();
  const newDraft = (start: Date, end: Date): Draft =>
    ({ title: "", start: wallTime(start, tz), end: wallTime(end, tz), timezone: tz, description: "" });

  const onSelect = (s: DateSelectArg) => {
    s.view.calendar.unselect();
    setDraft(newDraft(s.start, s.end));
  };
  const onEventClick = ({ event }: EventClickArg) => {
    const e = event.extendedProps as CalEvent;
    if (e.all_day) return;
    setDraft({ id: e.id, title: e.title, start: wallTime(e.start, e.timezone), end: wallTime(e.end, e.timezone),
      timezone: e.timezone, description: e.description, owner_name: e.owner_name });
  };
  const newEvent = () => {
    const start = new Date();
    start.setMinutes(start.getMinutes() < 30 ? 30 : 60, 0, 0);
    setDraft(newDraft(start, new Date(start.getTime() + 3600_000)));
  };

  if (me === undefined) return <main className="center"><p className="muted">Loading…</p></main>;

  if (me === null)
    return (
      <main className="center">
        <section className="card signin">
          <h1>Team Calendar</h1>
          <p className="muted">One shared Google Calendar for the team, with conflict checks before anything is booked.</p>
          {loginError && <p className="error" role="alert">Sign-in failed: {loginError.replaceAll("_", " ")}</p>}
          <a className="button primary" href="/api/auth/login">Sign in with Google</a>
        </section>
      </main>
    );

  return (
    <main className="app">
      <header className="bar">
        <h1>Team Calendar</h1>
        <ul className="legend" aria-label="People">
          {people.map((p) => (
            <li key={p.email}><span className="dot" style={{ background: p.color }} />{p.name}{p.email === me.email && " (you)"}</li>
          ))}
        </ul>
        <span className="spacer" />
        <span className="muted sync" role="status">
          {syncError ? `⚠ ${syncError}` : synced ? `Synced ${synced.toLocaleTimeString()}` : "Syncing…"}
        </span>
        <button type="button" onClick={refresh}>Refresh</button>
        <button type="button" className="primary" onClick={newEvent}>New event</button>
        <a className="button" href="/connect">Connect Claude</a>
        <button type="button" onClick={() => api("/auth/logout", { method: "POST" }).then(() => setMe(null))}>Sign out</button>
      </header>

      <div className="calendar">
        <FullCalendar
          ref={cal}
          plugins={[timeGridPlugin, interactionPlugin]}
          initialView="timeGridWeek"
          headerToolbar={{ left: "prev,next today", center: "title", right: "timeGridDay,timeGridWeek" }}
          buttonText={{ today: "Today", day: "Day", week: "Week" }}
          firstDay={1}
          height="100%"
          nowIndicator
          selectable
          selectMirror
          scrollTime="08:00:00"
          businessHours={{ daysOfWeek: [0, 1, 2, 3, 4, 5, 6], startTime: "09:00", endTime: "18:00" }}
          events={source}
          select={onSelect}
          eventClick={onEventClick}
          eventContent={EventChip}
        />
      </div>

      {draft && <EventDialog key={draft.id ?? draft.start} draft={draft} onClose={() => setDraft(null)} onSaved={refresh} />}
    </main>
  );
}

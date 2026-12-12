import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import {
    ArrowLeft,
    ArrowRight,
    CalendarDays,
    Clock3,
    Eye,
    MapPin,
    RefreshCw,
} from "lucide-react";
import api from "../../services/api";
import "./LecturerSchedulePage.css";

const WEEK_DAYS = [
    { code: 1, label: "Saturday", short: "Sat" },
    { code: 2, label: "Sunday", short: "Sun" },
    { code: 3, label: "Monday", short: "Mon" },
    { code: 4, label: "Tuesday", short: "Tue" },
    { code: 5, label: "Wednesday", short: "Wed" },
    { code: 6, label: "Thursday", short: "Thu" },
    { code: 7, label: "Friday", short: "Fri" },
];

function toLocalDateString(value) {
    const year = value.getFullYear();
    const month = String(value.getMonth() + 1).padStart(2, "0");
    const day = String(value.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
}

function dateFromString(value) {
    return new Date(`${value}T00:00:00`);
}

function shiftDate(value, days) {
    const next = dateFromString(value);
    next.setDate(next.getDate() + days);
    return toLocalDateString(next);
}

function formatWeekRange(start, end) {
    if (!start || !end) return "";
    const startDate = dateFromString(start);
    const endDate = dateFromString(end);
    const sameYear = startDate.getFullYear() === endDate.getFullYear();
    const startText = new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        ...(sameYear ? {} : { year: "numeric" }),
    }).format(startDate);
    const endText = new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
    }).format(endDate);
    return `${startText} – ${endText}`;
}

function getDisplayStatus(entry, dayDate, now) {
    const sessionStatus = (entry.session_status || "").toLowerCase();
    if (sessionStatus === "cancelled") return { key: "cancelled", label: "Cancelled" };
    if (entry.actual_start && !entry.actual_end) return { key: "ongoing", label: "Ongoing" };
    if (entry.actual_end || sessionStatus === "completed") {
        return { key: "completed", label: "Completed" };
    }

    const start = new Date(`${dayDate}T${entry.start_time}:00`);
    const end = new Date(`${dayDate}T${entry.end_time}:00`);
    if (now >= start && now < end) {
        return { key: "scheduled-now", label: "Scheduled now" };
    }
    if (now < start) return { key: "upcoming", label: "Upcoming" };
    return { key: "not-started", label: "Not started" };
}

function getErrorMessage(error, fallback = "The weekly schedule could not be loaded. Please try again.") {
    const detail = error?.response?.data?.detail;
    return typeof detail === "string"
        ? detail
        : fallback;
}

export default function LecturerSchedulePage() {
    const [searchParams] = useSearchParams();
    const [anchorDate, setAnchorDate] = useState(() => (
        searchParams.get("date") || toLocalDateString(new Date())
    ));
    const [schedule, setSchedule] = useState(null);
    const [loading, setLoading] = useState(true);
    const [refreshing, setRefreshing] = useState(false);
    const [error, setError] = useState("");
    const [now, setNow] = useState(() => new Date());

    useEffect(() => {
        let active = true;
        const loadSchedule = async (backgroundRefresh = false) => {
            if (backgroundRefresh) setRefreshing(true);
            else setLoading(true);
            try {
                const response = await api.get("/lecturer/schedule", {
                    params: { date: anchorDate },
                });
                if (active) {
                    setSchedule(response.data);
                    setError("");
                }
            } catch (requestError) {
                if (active) setError(getErrorMessage(requestError));
            } finally {
                if (active) {
                    setLoading(false);
                    setRefreshing(false);
                }
            }
        };

        loadSchedule();
        const interval = window.setInterval(() => loadSchedule(true), 60_000);
        return () => {
            active = false;
            window.clearInterval(interval);
        };
    }, [anchorDate]);

    useEffect(() => {
        const interval = window.setInterval(() => setNow(new Date()), 30_000);
        return () => window.clearInterval(interval);
    }, []);

    const entries = useMemo(() => (
        (schedule?.days || []).flatMap((day) => (
            day.entries.map((entry) => ({
                ...entry,
                displayStatus: getDisplayStatus(entry, day.date, now),
            }))
        ))
    ), [schedule, now]);

    const today = toLocalDateString(now);
    const todaysCount = (schedule?.days || [])
        .find((day) => day.date === today)?.entries.length || 0;
    const ongoingCount = entries.filter((entry) => entry.displayStatus.key === "ongoing").length;

    async function refreshSchedule() {
        setRefreshing(true);
        try {
            const response = await api.get("/lecturer/schedule", {
                params: { date: anchorDate },
            });
            setSchedule(response.data);
            setError("");
        } catch (requestError) {
            setError(getErrorMessage(requestError));
        } finally {
            setRefreshing(false);
        }
    }

    return (
        <main className="page lecturer-schedule">
            <header className="page-header lecturer-schedule__header">
                <div className="page-header__text">
                    <span className="lecturer-eyebrow">YOUR TEACHING WEEK</span>
                    <h1 className="page-header__title">Weekly schedule</h1>
                    <p className="page-header__subtitle">
                        Your assigned lectures, rooms, and live session status.
                    </p>
                </div>
                <div className="lecturer-week-controls" aria-label="Week navigation">
                    <button
                        type="button"
                        className="btn btn--secondary btn--icon"
                        aria-label="Previous week"
                        onClick={() => setAnchorDate((value) => shiftDate(value, -7))}
                    >
                        <ArrowLeft size={18} />
                    </button>
                    <div className="lecturer-week-controls__range" aria-live="polite">
                        <CalendarDays size={18} />
                        <span>{formatWeekRange(schedule?.week_start, schedule?.week_end) || "Loading week"}</span>
                    </div>
                    <button
                        type="button"
                        className="btn btn--secondary btn--icon"
                        aria-label="Next week"
                        onClick={() => setAnchorDate((value) => shiftDate(value, 7))}
                    >
                        <ArrowRight size={18} />
                    </button>
                    <button
                        type="button"
                        className="btn btn--ghost lecturer-today-button"
                        onClick={() => setAnchorDate(toLocalDateString(new Date()))}
                    >
                        Today
                    </button>
                </div>
            </header>

            {error && (
                <div className="alert alert--error lecturer-schedule__error" role="alert">
                    <div className="alert__body">{error}</div>
                    <button type="button" className="btn btn--ghost btn--sm" onClick={refreshSchedule}>
                        Try again
                    </button>
                </div>
            )}

            <section className="lecturer-summary" aria-label="Schedule summary">
                <div className="lecturer-summary__item">
                    <span className="lecturer-summary__label">Lectures this week</span>
                    <strong>{entries.length}</strong>
                </div>
                <div className="lecturer-summary__item">
                    <span className="lecturer-summary__label">On today</span>
                    <strong>{todaysCount}</strong>
                </div>
                <div className="lecturer-summary__item lecturer-summary__item--live">
                    <span className="lecturer-summary__label">In progress</span>
                    <strong><span className="lecturer-live-dot" />{ongoingCount}</strong>
                </div>
                <button
                    type="button"
                    className="btn btn--ghost btn--icon lecturer-refresh"
                    aria-label="Refresh schedule"
                    title="Refresh schedule"
                    onClick={refreshSchedule}
                    disabled={refreshing}
                >
                    <RefreshCw size={17} className={refreshing ? "lecturer-refresh__spinning" : ""} />
                </button>
            </section>

            <section className="lecturer-calendar" aria-label="Weekly timetable">
                {loading ? (
                    <div className="lecturer-loading" role="status">
                        <span className="spinner" />
                        <span>Loading your schedule…</span>
                    </div>
                ) : (
                    (schedule?.days || []).map((day) => {
                        const dayInfo = WEEK_DAYS.find((item) => item.code === day.day_of_week);
                        const isToday = day.date === today;
                        const dayEntries = day.entries
                            .map((entry) => ({
                                ...entry,
                                displayStatus: getDisplayStatus(entry, day.date, now),
                            }))
                            .sort((left, right) => left.start_time.localeCompare(right.start_time));

                        return (
                            <section
                                className={`lecturer-day${isToday ? " lecturer-day--today" : ""}`}
                                key={day.date}
                                aria-label={`${dayInfo.label}, ${day.date}`}
                            >
                                <header className="lecturer-day__header">
                                    <div>
                                        <span className="lecturer-day__name">{dayInfo.short}</span>
                                        <time dateTime={day.date}>
                                            {new Intl.DateTimeFormat(undefined, {
                                                month: "short",
                                                day: "numeric",
                                            }).format(dateFromString(day.date))}
                                        </time>
                                    </div>
                                    {isToday && <span className="lecturer-day__today">Today</span>}
                                </header>
                                <div className="lecturer-day__body">
                                    {dayEntries.length === 0 ? (
                                        <div className="lecturer-day__empty">No lectures</div>
                                    ) : dayEntries.map((entry) => (
                                        <article
                                            className={`lecturer-class lecturer-class--${entry.displayStatus.key}`}
                                            key={entry.slot_id}
                                        >
                                            <div className="lecturer-class__time">
                                                <Clock3 size={14} />
                                                <time>{entry.start_time}</time>
                                                <span>–</span>
                                                <time>{entry.end_time}</time>
                                            </div>
                                            <h3>{entry.course_code}</h3>
                                            <p className="lecturer-class__course-name">{entry.course_name}</p>
                                            <span className="lecturer-class__section">Section {entry.section_code}</span>
                                            <div className="lecturer-class__location">
                                                <MapPin size={14} />
                                                <span>{entry.hall_name}<small>{entry.building}</small></span>
                                            </div>
                                            <div className="lecturer-class__footer">
                                                <span className={`lecturer-status lecturer-status--${entry.displayStatus.key}`}>
                                                    {entry.displayStatus.key === "ongoing" && <span className="lecturer-live-dot" />}
                                                    {entry.displayStatus.label}
                                                </span>
                                                <span className="lecturer-class__role">{entry.instructor_role}</span>
                                            </div>
                                            {entry.actual_start && (
                                                <p className="lecturer-class__actual">
                                                    Started {new Intl.DateTimeFormat(undefined, {
                                                        hour: "numeric",
                                                        minute: "2-digit",
                                                    }).format(new Date(entry.actual_start))}
                                                    {entry.actual_end && ` · Ended ${new Intl.DateTimeFormat(undefined, {
                                                        hour: "numeric",
                                                        minute: "2-digit",
                                                    }).format(new Date(entry.actual_end))}`}
                                                </p>
                                            )}
                                            <Link
                                                to={`/lecturer/lectures/${entry.slot_id}?date=${day.date}`}
                                                className="btn btn--secondary btn--sm lecturer-class__details"
                                            >
                                                <Eye size={14} />
                                                View details
                                            </Link>
                                        </article>
                                    ))}
                                </div>
                            </section>
                        );
                    })
                )}
            </section>

        </main>
    );
}

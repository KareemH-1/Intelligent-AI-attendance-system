import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, Search } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";
import api from "../../services/api";
import "./LecturerSchedulePage.css";

const PAGE_SIZE = 20;
const ATTENDANCE_STATES = ["Present", "Absent", "Late"];

function getErrorMessage(error, fallback) {
    const detail = error?.response?.data?.detail;
    return typeof detail === "string" ? detail : fallback;
}

function formatDate(value) {
    if (!value) return "—";
    return new Intl.DateTimeFormat(undefined, {
        weekday: "long",
        month: "long",
        day: "numeric",
        year: "numeric",
    }).format(new Date(`${value}T00:00:00`));
}

function formatDateTime(value) {
    if (!value) return "—";
    return new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
    }).format(new Date(value));
}

export default function LecturerLectureDetailsPage() {
    const { slotId } = useParams();
    const [searchParams] = useSearchParams();
    const lectureDate = searchParams.get("date");
    const [lecture, setLecture] = useState(null);
    const [students, setStudents] = useState([]);
    const [analytics, setAnalytics] = useState(null);
    const [pagination, setPagination] = useState(null);
    const [searchText, setSearchText] = useState("");
    const [search, setSearch] = useState("");
    const [offset, setOffset] = useState(0);
    const [drafts, setDrafts] = useState({});
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [saveError, setSaveError] = useState("");
    const [saveMessage, setSaveMessage] = useState("");
    const [savingStudentId, setSavingStudentId] = useState(null);
    const [refreshKey, setRefreshKey] = useState(0);
    const searchTimer = useRef(null);

    useEffect(() => {
        let active = true;
        async function loadDetails() {
            if (!lectureDate) {
                setError("A lecture date is required to load attendance.");
                setLoading(false);
                return;
            }
            setLoading(true);
            setError("");
            try {
                const response = await api.get(
                    `/lecturer/schedule/slots/${slotId}`,
                    {
                        params: {
                            date: lectureDate,
                            search,
                            limit: PAGE_SIZE,
                            offset,
                        },
                    },
                );
                if (!active) return;
                setLecture(response.data.session);
                setStudents(response.data.students);
                setAnalytics(response.data.analytics);
                setPagination(response.data.pagination);
                setDrafts(Object.fromEntries(
                    response.data.students.map((student) => [
                        student.student_id,
                        student.attendance_status || "",
                    ]),
                ));
            } catch (requestError) {
                if (active) {
                    setError(getErrorMessage(
                        requestError,
                        "Could not load this lecture's student attendance.",
                    ));
                }
            } finally {
                if (active) setLoading(false);
            }
        }

        loadDetails();
        return () => {
            active = false;
        };
    }, [slotId, lectureDate, search, offset, refreshKey]);

    useEffect(() => () => window.clearTimeout(searchTimer.current), []);

    function handleSearchChange(value) {
        setSearchText(value);
        window.clearTimeout(searchTimer.current);
        searchTimer.current = window.setTimeout(() => {
            setOffset(0);
            setSearch(value.trim());
        }, 300);
    }

    async function saveAttendance(student) {
        const attendanceStatus = drafts[student.student_id];
        if (!attendanceStatus || !lecture?.session_id) return;

        setSavingStudentId(student.student_id);
        setSaveError("");
        setSaveMessage("");
        try {
            await api.patch(
                `/lecturer/sessions/${lecture.session_id}/attendance/${student.student_id}`,
                { attendance_status: attendanceStatus },
            );
            setSaveMessage(`Attendance saved for ${student.full_name}.`);
            setRefreshKey((current) => current + 1);
        } catch (requestError) {
            setSaveError(getErrorMessage(
                requestError,
                "Attendance could not be saved. Please try again.",
            ));
        } finally {
            setSavingStudentId(null);
        }
    }

    const total = pagination?.total || 0;
    const firstItem = total === 0 ? 0 : offset + 1;
    const lastItem = Math.min(offset + students.length, total);
    const pageNumber = Math.floor(offset / PAGE_SIZE) + 1;
    const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
    const editingDisabled = !lecture?.session_id
        || lecture?.session_status === "Cancelled";

    return (
        <main className="page lecturer-details-page">
            <header className="page-header lecturer-details-page__header">
                <div className="page-header__text">
                    <Link
                        to={`/lecturer/schedule?date=${lectureDate || ""}`}
                        className="link-plain lecturer-details-back"
                    >
                        <ArrowLeft size={16} /> Back to weekly schedule
                    </Link>
                    <h1 className="page-header__title">
                        {lecture?.course_code || "Lecture details"}
                    </h1>
                    <p className="page-header__subtitle">
                        {lecture?.course_name} · Section {lecture?.section_code}
                    </p>
                </div>
                {lecture && (
                    <div className="lecturer-details-session">
                        <span>{formatDate(lecture.session_date)}</span>
                        <span aria-hidden="true">·</span>
                        <span>{lecture.scheduled_start}–{lecture.scheduled_end}</span>
                        <span aria-hidden="true">·</span>
                        <span>{lecture.hall_name}, {lecture.building}</span>
                    </div>
                )}
            </header>

            {error && <div className="alert alert--error" role="alert">{error}</div>}

            {analytics && (
                <section className="lecturer-analytics" aria-label="Attendance analytics">
                    <div><span>Enrolled</span><strong>{analytics.enrolled_count}</strong></div>
                    <div><span>Present</span><strong>{analytics.present_count}</strong></div>
                    <div><span>Absent</span><strong>{analytics.absent_count}</strong></div>
                    <div><span>Late</span><strong>{analytics.late_count}</strong></div>
                    <div><span>Unrecorded</span><strong>{analytics.unrecorded_count}</strong></div>
                    <div><span>Attendance rate</span><strong>{analytics.attendance_rate}%</strong></div>
                </section>
            )}

            {!loading && lecture && !lecture.session_id && (
                <div className="alert alert--info lecturer-detail-notice">
                    This lecture session has not been opened yet. You can review enrolled students, but attendance cannot be recorded until a session exists.
                </div>
            )}
            {!loading && lecture?.session_status === "Cancelled" && (
                <div className="alert alert--error lecturer-detail-notice">
                    Attendance cannot be changed for a cancelled lecture.
                </div>
            )}
            {saveError && <div className="alert alert--error lecturer-detail-notice" role="alert">{saveError}</div>}
            {saveMessage && <div className="alert alert--success lecturer-detail-notice" role="status">{saveMessage}</div>}

            <section className="section">
                <div className="lecturer-detail-toolbar">
                    <label className="search lecturer-detail-search">
                        <Search size={18} className="search__icon" />
                        <input
                            className="input"
                            type="search"
                            role="searchbox"
                            placeholder="Search students by name or university ID"
                            value={searchText}
                            onChange={(event) => handleSearchChange(event.target.value)}
                        />
                    </label>
                    <span className="lecturer-detail-date">
                        {total} {search ? "matching" : "enrolled"} student{total === 1 ? "" : "s"}
                    </span>
                </div>

                <div className="card">
                    {loading ? (
                        <div className="loading-state" role="status">
                            <div className="spinner" />
                            <p>Loading students…</p>
                        </div>
                    ) : students.length === 0 ? (
                        <div className="empty-state">
                            <h3>{search ? "No students found" : "No students enrolled"}</h3>
                            <p>{search ? "Try a different name or university ID." : "This offering has no enrolled students."}</p>
                        </div>
                    ) : (
                        <>
                            <div className="table-wrap lecturer-attendance-table-wrap">
                                <table className="table lecturer-attendance-table">
                                    <thead>
                                        <tr>
                                            <th>Student</th>
                                            <th>University ID</th>
                                            <th>Current status</th>
                                            <th>Check-in time</th>
                                            <th>Recorded at</th>
                                            <th>Set attendance</th>
                                            <th aria-label="Save changes" />
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {students.map((student) => {
                                            const selectedStatus = drafts[student.student_id] || "";
                                            const isChanged = selectedStatus !== (student.attendance_status || "");
                                            return (
                                                <tr key={student.student_id}>
                                                    <td>{student.full_name}</td>
                                                    <td className="mono">{student.university_id}</td>
                                                    <td>
                                                        <span className={`lecturer-attendance-status${student.attendance_status ? ` lecturer-attendance-status--${student.attendance_status.toLowerCase()}` : " is-unrecorded"}`}>
                                                            {student.attendance_status || "Unrecorded"}
                                                        </span>
                                                        {student.verification_method && (
                                                            <small className="lecturer-attendance-method">
                                                                {student.verification_method}
                                                            </small>
                                                        )}
                                                    </td>
                                                    <td>{formatDateTime(student.check_in_time)}</td>
                                                    <td>{formatDateTime(student.recorded_at)}</td>
                                                    <td>
                                                        <fieldset
                                                            className="lecturer-attendance-radio-group"
                                                            disabled={editingDisabled || loading || savingStudentId !== null}
                                                        >
                                                            <legend className="sr-only">
                                                                Attendance for {student.full_name}
                                                            </legend>
                                                            {ATTENDANCE_STATES.map((state) => (
                                                                <label className="lecturer-attendance-radio" key={state}>
                                                                    <input
                                                                        type="radio"
                                                                        name={`attendance-${student.student_id}`}
                                                                        value={state}
                                                                        checked={selectedStatus === state}
                                                                        onChange={() => setDrafts((current) => ({
                                                                            ...current,
                                                                            [student.student_id]: state,
                                                                        }))}
                                                                    />
                                                                    <span>{state}</span>
                                                                </label>
                                                            ))}
                                                        </fieldset>
                                                    </td>
                                                    <td>
                                                        <button
                                                            type="button"
                                                            className="btn btn--primary btn--sm"
                                                            onClick={() => saveAttendance(student)}
                                                            disabled={
                                                                editingDisabled
                                                                || loading
                                                                || !selectedStatus
                                                                || !isChanged
                                                                || savingStudentId !== null
                                                            }
                                                        >
                                                            <Check size={14} />
                                                            {savingStudentId === student.student_id ? "Saving" : "Save"}
                                                        </button>
                                                    </td>
                                                </tr>
                                            );
                                        })}
                                    </tbody>
                                </table>
                            </div>
                            <footer className="lecturer-details-footer">
                                <span>
                                    Showing {firstItem}–{lastItem} of {total} · Page {pageNumber} of {pageCount}
                                </span>
                                <div className="lecturer-details-footer__actions">
                                    <button
                                        type="button"
                                        className="btn btn--secondary btn--sm"
                                        disabled={offset === 0 || loading}
                                        onClick={() => setOffset((current) => Math.max(0, current - PAGE_SIZE))}
                                    >
                                        Previous
                                    </button>
                                    <button
                                        type="button"
                                        className="btn btn--secondary btn--sm"
                                        disabled={!pagination?.has_more || loading}
                                        onClick={() => setOffset((current) => current + PAGE_SIZE)}
                                    >
                                        Next
                                    </button>
                                </div>
                            </footer>
                        </>
                    )}
                </div>
            </section>
        </main>
    );
}

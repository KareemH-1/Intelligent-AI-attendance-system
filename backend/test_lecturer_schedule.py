from datetime import date, datetime, time
from unittest.mock import patch

from fastapi import HTTPException
import pytest

from auth.dependencies import require_lecturer_or_ta
from lecturer.router import (
    correct_student_attendance,
    get_schedule_slot_details,
    get_weekly_schedule,
    summarize_attendance,
)
from lecturer.schemas import AttendanceCorrectionRequest


class FakeCursor:
    def __init__(self, instructor, rows):
        self.instructor = instructor
        self.rows = rows
        self.query_index = 0
        self.queries = []

    def execute(self, query, *parameters):
        self.queries.append((query, parameters))
        self.query_index += 1

    def fetchone(self):
        return self.instructor

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, instructor, rows):
        self.cursor_instance = FakeCursor(instructor, rows)
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def close(self):
        self.closed = True


class MutationCursor:
    def __init__(self, fetchone_results):
        self.fetchone_results = list(fetchone_results)
        self.queries = []

    def execute(self, query, *parameters):
        self.queries.append((query, parameters))

    def fetchone(self):
        return self.fetchone_results.pop(0)


class MutationConnection:
    def __init__(self, fetchone_results):
        self.cursor_instance = MutationCursor(fetchone_results)
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.autocommit = True

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class DetailsCursor:
    def __init__(self, fetchone_results, rows):
        self.fetchone_results = list(fetchone_results)
        self.rows = rows
        self.queries = []

    def execute(self, query, *parameters):
        self.queries.append((query, parameters))

    def fetchone(self):
        return self.fetchone_results.pop(0)

    def fetchall(self):
        return self.rows


class DetailsConnection:
    def __init__(self, fetchone_results, rows):
        self.cursor_instance = DetailsCursor(fetchone_results, rows)
        self.closed = False

    def cursor(self):
        return self.cursor_instance

    def close(self):
        self.closed = True


def schedule_row(slot_id, day_of_week, semester_start, session_id=None):
    return (
        slot_id,
        41,
        "BIO101",
        "Introduction to Biology",
        14,
        "A",
        "Hall 2",
        "Science Building",
        day_of_week,
        time(9, 0),
        time(10, 30),
        "Lecturer",
        7,
        None,
        "Dr. Lecturer",
        None,
        session_id,
        "Active" if session_id else None,
        datetime(2026, 12, 14, 9, 5) if session_id else None,
        None,
        semester_start,
        date(2026, 12, 20),
        99,
    )


def test_weekly_schedule_clips_semester_days_and_uses_authenticated_assignment():
    connection = FakeConnection(
        (7, "Lecturer", "Dr. Lecturer"),
        [
            schedule_row(1, 1, date(2026, 12, 14)),
            schedule_row(2, 3, date(2026, 12, 14), session_id=22),
        ],
    )
    account = {"account_id": 42, "role": "Lecturer", "must_change_password": False}

    with patch("lecturer.router.get_connection", return_value=connection):
        result = get_weekly_schedule(date(2026, 12, 15), account)

    assert result["week_start"] == "2026-12-12"
    assert result["week_end"] == "2026-12-18"
    assert len(result["days"]) == 7
    assert result["days"][0]["entries"] == []
    monday = result["days"][2]
    assert monday["date"] == "2026-12-14"
    assert monday["entries"][0]["session_id"] == 22
    assert monday["entries"][0]["instructor_assignment"]["role"] == "Lecturer"
    assert "ts.is_active = 1" in connection.cursor_instance.queries[1][0]
    assert connection.cursor_instance.queries[1][1][0] == 7
    assert connection.closed


def test_lecturer_dependency_rejects_non_instructor_accounts():
    try:
        require_lecturer_or_ta(
            {"role": "Student", "must_change_password": False}
        )
    except HTTPException as error:
        assert error.status_code == 403
    else:
        raise AssertionError("Student account should not access the lecturer dashboard.")


def test_lecture_details_searches_and_paginates_the_enrolled_roster():
    slot = (
        3,
        22,
        date(2026, 12, 14),
        time(9, 0),
        time(10, 30),
        "Active",
        datetime(2026, 12, 14, 9, 3),
        None,
        41,
        "BIO101",
        "Introduction to Biology",
        14,
        "A",
        "Hall 2",
        "Science Building",
        "Lecturer",
        time(9, 0),
        time(10, 30),
    )
    student = (38, "U38", "Student 38", None, None, None, None, None)
    connection = DetailsConnection(
        [
            (7, "Lecturer", "Dr. Lecturer"),
            slot,
            (21, 10, 2, 4),
            (21,),
        ],
        [student],
    )
    account = {"account_id": 42, "role": "Lecturer", "must_change_password": False}

    with patch("lecturer.router.get_connection", return_value=connection):
        result = get_schedule_slot_details(
            3,
            date(2026, 12, 14),
            search=" student ",
            limit=10,
            offset=10,
            account=account,
        )

    assert result["analytics"] == {
        "enrolled_count": 21,
        "present_count": 10,
        "late_count": 2,
        "absent_count": 4,
        "unrecorded_count": 5,
        "attendance_rate": 57.1,
    }
    assert result["students"][0]["attendance_status"] is None
    assert result["pagination"] == {
        "total": 21,
        "offset": 10,
        "limit": 10,
        "has_more": True,
    }
    assert "OFFSET ? ROWS" in connection.cursor_instance.queries[-1][0]
    assert connection.cursor_instance.queries[-1][1][-2:] == (10, 10)
    assert connection.closed


def test_attendance_summary_counts_unrecorded_students_in_the_rate_denominator():
    summary = summarize_attendance([
        {"attendance_status": "Present"},
        {"attendance_status": "Late"},
        {"attendance_status": "Absent"},
        {"attendance_status": None},
        {"attendance_status": None},
    ])

    assert summary == {
        "enrolled_count": 5,
        "present_count": 1,
        "late_count": 1,
        "absent_count": 1,
        "unrecorded_count": 2,
        "attendance_rate": 40.0,
    }


def test_attendance_summary_handles_empty_offerings():
    assert summarize_attendance([]) == {
        "enrolled_count": 0,
        "present_count": 0,
        "late_count": 0,
        "absent_count": 0,
        "unrecorded_count": 0,
        "attendance_rate": 0,
    }


@pytest.mark.parametrize(
    ("existing_attendance", "expected_query", "expected_action", "status"),
    [
        (None, "INSERT INTO StudentAttendance", "recorded", "Late"),
        ((81,), "UPDATE StudentAttendance", "updated", "Late"),
        (None, "INSERT INTO StudentAttendance", "recorded", "Absent"),
        ((81,), "UPDATE StudentAttendance", "updated", "Absent"),
    ],
)
def test_lecturer_can_manually_add_or_correct_enrolled_student_attendance(
    existing_attendance,
    expected_query,
    expected_action,
    status,
):
    connection = MutationConnection([
        (7, "Lecturer", "Dr. Lecturer"),
        (22, 14, "Completed"),
        (1,),
        existing_attendance,
    ])
    account = {"account_id": 42, "role": "Lecturer", "must_change_password": False}

    with patch("lecturer.router.get_connection", return_value=connection):
        result = correct_student_attendance(
            22,
            38,
            AttendanceCorrectionRequest(attendance_status=status),
            account,
        )

    assert result["action"] == expected_action
    assert any(expected_query in query for query, _ in connection.cursor_instance.queries)
    assert any(
        "verification_method = 'Manual'" in query
        or "'Manual'" in query
        for query, _ in connection.cursor_instance.queries
    )
    assert connection.committed
    assert not connection.rolled_back
    assert connection.closed

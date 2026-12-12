from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import require_lecturer_or_ta
from database import get_connection
from lecturer.schemas import AttendanceCorrectionRequest


router = APIRouter(prefix="/lecturer", tags=["Lecturer Dashboard"])


def format_time(value: time | str) -> str:
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return str(value)[:5]


def format_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def saturday_week_start(value: date) -> date:
    return value - timedelta(days=(value.weekday() + 2) % 7)


def get_authenticated_instructor(cursor, account_id: int):
    cursor.execute(
        """
        SELECT i.instructor_id, i.instructor_type, p.full_name
        FROM UserAccounts ua
        INNER JOIN Instructors i ON i.person_id = ua.person_id
        INNER JOIN People p ON p.person_id = i.person_id
        WHERE ua.account_id = ?
          AND i.instructor_type IN ('Lecturer', 'TA')
        """,
        account_id,
    )
    instructor = cursor.fetchone()
    if instructor is None:
        raise HTTPException(
            status_code=403,
            detail="The authenticated account is not linked to an instructor.",
        )
    return instructor


def summarize_attendance(students: list[dict]) -> dict:
    present_count = sum(
        student["attendance_status"] == "Present" for student in students
    )
    late_count = sum(
        student["attendance_status"] == "Late" for student in students
    )
    absent_count = sum(
        student["attendance_status"] == "Absent" for student in students
    )
    return summarize_attendance_counts(
        len(students),
        present_count,
        late_count,
        absent_count,
    )


def summarize_attendance_counts(
    enrolled_count: int,
    present_count: int,
    late_count: int,
    absent_count: int,
) -> dict:
    attended_count = present_count + late_count
    return {
        "enrolled_count": enrolled_count,
        "present_count": present_count,
        "late_count": late_count,
        "absent_count": absent_count,
        "unrecorded_count": enrolled_count - attended_count - absent_count,
        "attendance_rate": round(attended_count * 100 / enrolled_count, 1)
        if enrolled_count
        else 0,
    }


def get_assigned_session(cursor, instructor_id: int, session_id: int):
    cursor.execute(
        """
        SELECT ls.session_id, co.offering_id, ls.session_status
        FROM LectureSessions ls
        INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
        INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
        INNER JOIN Instructors i ON i.instructor_id = ?
        INNER JOIN InstructorOfferings io
            ON io.instructor_id = i.instructor_id
           AND io.offering_id = co.offering_id
           AND io.instructor_role = i.instructor_type
        WHERE ls.session_id = ?
          AND (
                ls.primary_instructor_id = i.instructor_id
                OR ls.ta_instructor_id = i.instructor_id
                OR ts.primary_instructor_id = i.instructor_id
                OR ts.ta_instructor_id = i.instructor_id
              )
        """,
        instructor_id,
        session_id,
    )
    return cursor.fetchone()


@router.get("/schedule")
def get_weekly_schedule(
    week_of: date | None = Query(default=None, alias="date"),
    account: dict = Depends(require_lecturer_or_ta),
):
    requested_date = week_of or date.today()
    week_start = saturday_week_start(requested_date)
    week_end = week_start + timedelta(days=6)
    days_by_code = {
        ((day.weekday() + 2) % 7) + 1: day
        for day in (week_start + timedelta(days=offset) for offset in range(7))
    }

    connection = get_connection()
    try:
        cursor = connection.cursor()
        instructor = get_authenticated_instructor(cursor, account["account_id"])
        instructor_id = instructor[0]
        cursor.execute(
            """
            SELECT
                ts.slot_id,
                c.course_id,
                c.course_code,
                c.course_name,
                co.offering_id,
                co.section_code,
                lh.hall_name,
                lh.building,
                ts.day_of_week,
                ts.start_time,
                ts.end_time,
                io.instructor_role,
                ts.primary_instructor_id,
                ts.ta_instructor_id,
                primary_person.full_name,
                ta_person.full_name,
                ls.session_id,
                ls.session_status,
                ls.actual_start,
                ls.actual_end,
                s.start_date,
                s.end_date,
                io.instructor_offering_id
            FROM TimetableSlots ts
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Courses c ON c.course_id = co.course_id
            INNER JOIN LectureHalls lh ON lh.hall_id = ts.hall_id
            INNER JOIN Instructors i ON i.instructor_id = ?
            INNER JOIN InstructorOfferings io
                ON io.instructor_id = i.instructor_id
               AND io.offering_id = co.offering_id
               AND io.instructor_role = i.instructor_type
            INNER JOIN Instructors primary_instructor
                ON primary_instructor.instructor_id = ts.primary_instructor_id
            INNER JOIN People primary_person
                ON primary_person.person_id = primary_instructor.person_id
            LEFT JOIN Instructors ta_instructor
                ON ta_instructor.instructor_id = ts.ta_instructor_id
            LEFT JOIN People ta_person
                ON ta_person.person_id = ta_instructor.person_id
            LEFT JOIN LectureSessions ls
                ON ls.slot_id = ts.slot_id
               AND ls.session_date BETWEEN ? AND ?
            WHERE ts.is_active = 1
              AND (ts.primary_instructor_id = i.instructor_id
                   OR ts.ta_instructor_id = i.instructor_id)
              AND s.start_date <= ?
              AND s.end_date >= ?
            ORDER BY ts.day_of_week, ts.start_time, c.course_code
            """,
            instructor_id,
            week_start,
            week_end,
            week_end,
            week_start,
        )

        days = [
            {
                "date": (week_start + timedelta(days=offset)).isoformat(),
                "day_of_week": ((week_start + timedelta(days=offset)).weekday() + 2) % 7 + 1,
                "entries": [],
            }
            for offset in range(7)
        ]
        days_by_date = {day["date"]: day for day in days}

        for row in cursor.fetchall():
            occurrence_date = days_by_code[row[8]]
            if not (row[20] <= occurrence_date <= row[21]):
                continue

            assigned_as = row[11]
            days_by_date[occurrence_date.isoformat()]["entries"].append(
                {
                    "slot_id": row[0],
                    "course_id": row[1],
                    "course_code": row[2],
                    "course_name": row[3],
                    "course_offering_id": row[4],
                    "offering_id": row[4],
                    "section_code": row[5],
                    "hall_name": row[6],
                    "building": row[7],
                    "day_of_week": row[8],
                    "start_time": format_time(row[9]),
                    "end_time": format_time(row[10]),
                    "instructor_id": instructor_id,
                    "instructor_name": instructor[2],
                    "instructor_role": assigned_as,
                    "instructor_assignment": {
                        "instructor_id": instructor_id,
                        "role": assigned_as,
                    },
                    "primary_instructor_id": row[12],
                    "primary_instructor_name": row[14],
                    "ta_instructor_id": row[13],
                    "ta_instructor_name": row[15],
                    "session_id": row[16],
                    "session_status": row[17],
                    "actual_start": format_datetime(row[18]),
                    "actual_end": format_datetime(row[19]),
                    "instructor_offering_id": row[22],
                }
            )

        return {
            "instructor": {
                "instructor_id": instructor_id,
                "instructor_type": instructor[1],
                "full_name": instructor[2],
            },
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "days": days,
        }
    finally:
        connection.close()


@router.get("/schedule/slots/{slot_id}")
def get_schedule_slot_details(
    slot_id: int,
    week_of: date = Query(alias="date"),
    search: str = Query(default="", max_length=150),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    account: dict = Depends(require_lecturer_or_ta),
):
    day_of_week = ((week_of.weekday() + 2) % 7) + 1
    connection = get_connection()
    try:
        cursor = connection.cursor()
        instructor = get_authenticated_instructor(cursor, account["account_id"])
        instructor_id = instructor[0]
        cursor.execute(
            """
            SELECT
                ts.slot_id,
                ls.session_id,
                ls.session_date,
                ls.scheduled_start,
                ls.scheduled_end,
                ls.session_status,
                ls.actual_start,
                ls.actual_end,
                c.course_id,
                c.course_code,
                c.course_name,
                co.offering_id,
                co.section_code,
                lh.hall_name,
                lh.building,
                io.instructor_role,
                ts.start_time,
                ts.end_time
            FROM TimetableSlots ts
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Courses c ON c.course_id = co.course_id
            INNER JOIN LectureHalls lh ON lh.hall_id = ts.hall_id
            INNER JOIN Instructors i ON i.instructor_id = ?
            INNER JOIN InstructorOfferings io
                ON io.instructor_id = i.instructor_id
               AND io.offering_id = co.offering_id
               AND io.instructor_role = i.instructor_type
            LEFT JOIN LectureSessions ls
                ON ls.slot_id = ts.slot_id
               AND ls.session_date = ?
            WHERE ts.slot_id = ?
              AND ts.is_active = 1
              AND ts.day_of_week = ?
              AND (ts.primary_instructor_id = i.instructor_id
                   OR ts.ta_instructor_id = i.instructor_id)
              AND s.start_date <= ?
              AND s.end_date >= ?
            """,
            instructor_id,
            week_of,
            slot_id,
            day_of_week,
            week_of,
            week_of,
        )
        slot = cursor.fetchone()
        if slot is None:
            raise HTTPException(status_code=404, detail="Lecture not found.")

        search = search.strip()
        search_pattern = f"%{search}%"
        cursor.execute(
            """
            SELECT
                COUNT(*),
                SUM(CASE WHEN sa.attendance_status = 'Present' THEN 1 ELSE 0 END),
                SUM(CASE WHEN sa.attendance_status = 'Late' THEN 1 ELSE 0 END),
                SUM(CASE WHEN sa.attendance_status = 'Absent' THEN 1 ELSE 0 END)
            FROM Enrollments e
            LEFT JOIN StudentAttendance sa
                ON sa.session_id = ?
               AND sa.student_id = e.student_id
            WHERE e.offering_id = ?
            """,
            slot[1],
            slot[11],
        )
        totals = cursor.fetchone()
        analytics = summarize_attendance_counts(
            totals[0] or 0,
            totals[1] or 0,
            totals[2] or 0,
            totals[3] or 0,
        )
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM Enrollments e
            INNER JOIN Students s ON s.student_id = e.student_id
            INNER JOIN People p ON p.person_id = s.person_id
            WHERE e.offering_id = ?
              AND (
                    ? = ''
                    OR p.university_id LIKE ?
                    OR p.full_name LIKE ?
                  )
            """,
            slot[11],
            search,
            search_pattern,
            search_pattern,
        )
        filtered_total = cursor.fetchone()[0]
        cursor.execute(
            """
            SELECT
                s.student_id,
                p.university_id,
                p.full_name,
                sa.attendance_id,
                sa.attendance_status,
                sa.check_in_time,
                sa.verification_method,
                sa.recorded_at
            FROM Enrollments e
            INNER JOIN Students s ON s.student_id = e.student_id
            INNER JOIN People p ON p.person_id = s.person_id
            LEFT JOIN StudentAttendance sa
                ON sa.session_id = ?
               AND sa.student_id = e.student_id
            WHERE e.offering_id = ?
              AND (
                    ? = ''
                    OR p.university_id LIKE ?
                    OR p.full_name LIKE ?
                  )
            ORDER BY p.full_name, p.university_id
            OFFSET ? ROWS
            FETCH NEXT ? ROWS ONLY
            """,
            slot[1],
            slot[11],
            search,
            search_pattern,
            search_pattern,
            offset,
            limit,
        )
        students = [
            {
                "student_id": row[0],
                "university_id": row[1],
                "full_name": row[2],
                "attendance_id": row[3],
                "attendance_status": row[4],
                "check_in_time": format_datetime(row[5]),
                "verification_method": row[6],
                "recorded_at": format_datetime(row[7]),
            }
            for row in cursor.fetchall()
        ]

        return {
            "session": {
                "slot_id": slot[0],
                "session_id": slot[1],
                "session_date": week_of.isoformat(),
                "scheduled_start": format_time(slot[3] or slot[16]),
                "scheduled_end": format_time(slot[4] or slot[17]),
                "session_status": slot[5],
                "actual_start": format_datetime(slot[6]),
                "actual_end": format_datetime(slot[7]),
                "course_id": slot[8],
                "course_code": slot[9],
                "course_name": slot[10],
                "course_offering_id": slot[11],
                "section_code": slot[12],
                "hall_name": slot[13],
                "building": slot[14],
                "instructor_role": slot[15],
            },
            "analytics": analytics,
            "students": students,
            "pagination": {
                "total": filtered_total,
                "offset": offset,
                "limit": limit,
                "has_more": offset + len(students) < filtered_total,
            },
        }
    finally:
        connection.close()


@router.patch("/sessions/{session_id}/attendance/{student_id}")
def correct_student_attendance(
    session_id: int,
    student_id: int,
    request: AttendanceCorrectionRequest,
    account: dict = Depends(require_lecturer_or_ta),
):
    connection = get_connection()
    try:
        connection.autocommit = False
        cursor = connection.cursor()
        instructor = get_authenticated_instructor(cursor, account["account_id"])
        assigned_session = get_assigned_session(
            cursor,
            instructor[0],
            session_id,
        )
        if assigned_session is None:
            raise HTTPException(status_code=404, detail="Lecture session not found.")
        if assigned_session[2] == "Cancelled":
            raise HTTPException(
                status_code=409,
                detail="Attendance cannot be changed for a cancelled lecture.",
            )

        cursor.execute(
            """
            SELECT 1
            FROM Enrollments WITH (UPDLOCK, HOLDLOCK)
            WHERE student_id = ? AND offering_id = ?
            """,
            student_id,
            assigned_session[1],
        )
        if cursor.fetchone() is None:
            raise HTTPException(
                status_code=404,
                detail="Student is not enrolled in this lecture offering.",
            )

        cursor.execute(
            """
            SELECT attendance_id
            FROM StudentAttendance WITH (UPDLOCK, HOLDLOCK)
            WHERE session_id = ? AND student_id = ?
            """,
            session_id,
            student_id,
        )
        attendance = cursor.fetchone()
        if attendance is None:
            cursor.execute(
                """
                INSERT INTO StudentAttendance
                    (session_id, student_id, check_in_time,
                     attendance_status, verification_method)
                VALUES (
                    ?, ?, CASE WHEN ? = 'Absent' THEN NULL ELSE SYSDATETIME() END,
                    ?, 'Manual'
                )
                """,
                session_id,
                student_id,
                request.attendance_status,
                request.attendance_status,
            )
            action = "recorded"
        else:
            cursor.execute(
                """
                UPDATE StudentAttendance
                SET check_in_time = CASE
                        WHEN ? = 'Absent' THEN NULL
                        WHEN attendance_status = 'Absent' OR check_in_time IS NULL
                            THEN SYSDATETIME()
                        ELSE check_in_time
                    END,
                    attendance_status = ?,
                    verification_method = 'Manual',
                    recorded_at = SYSDATETIME()
                WHERE attendance_id = ?
                """,
                request.attendance_status,
                request.attendance_status,
                attendance[0],
            )
            action = "updated"

        connection.commit()
        return {
            "message": f"Attendance {action} successfully.",
            "action": action,
            "attendance_status": request.attendance_status,
            "verification_method": "Manual",
        }
    except HTTPException:
        connection.rollback()
        raise
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

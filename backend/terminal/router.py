import secrets
from datetime import datetime, time, timedelta

import pyodbc
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from auth.security import (
    TERMINAL_TOKEN_LIFETIME_SECONDS,
    create_terminal_access_token,
    hash_password,
    verify_password,
)
from database import get_connection
from terminal.dependencies import get_current_terminal
from terminal.lifecycle import expire_sessions
from terminal.recognition import (
    MAX_IMAGE_SIZE,
    FaceCapture,
    extract_embedding,
    extract_face_capture,
    identify_person,
)
from terminal.schemas import TerminalLoginRequest
from vision_layer.embedding_service import embedding_service


router = APIRouter(prefix="/terminal", tags=["Hall Terminal"])
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))
LATE_GRACE_MINUTES = 15


def get_local_now(cursor) -> datetime:
    cursor.execute("SELECT SYSDATETIME()")
    return cursor.fetchone()[0]


def timetable_day(local_date) -> int:
    return (local_date.weekday() + 2) % 7 + 1


def format_time(value: time) -> str:
    return value.strftime("%H:%M")


def face_box_payload(face_capture: FaceCapture) -> dict:
    x1, y1, x2, y2 = face_capture.bbox
    return {
        "x": x1,
        "y": y1,
        "width": x2 - x1,
        "height": y2 - y1,
        "frame_width": face_capture.frame_width,
        "frame_height": face_capture.frame_height,
    }


def session_summary(cursor, session_id: int, hall_id: int) -> dict | None:
    cursor.execute(
        """
        SELECT
            ls.session_id,
            ls.slot_id,
            ls.session_date,
            ls.scheduled_start,
            ls.scheduled_end,
            ls.actual_start,
            ls.actual_end,
            ls.session_status,
            co.offering_id,
            c.course_code,
            c.course_name,
            co.section_code,
            p.full_name,
            i.instructor_type,
            SYSDATETIME(),
            (
                SELECT COUNT(*)
                FROM StudentAttendance sa
                WHERE sa.session_id = ls.session_id
              AND sa.attendance_status IN ('Present', 'Late')
            )
        FROM LectureSessions ls
        INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
        INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
        INNER JOIN Courses c ON c.course_id = co.course_id
        INNER JOIN Instructors i ON i.instructor_id = ls.primary_instructor_id
        INNER JOIN People p ON p.person_id = i.person_id
        WHERE ls.session_id = ?
          AND ts.hall_id = ?
        """,
        session_id,
        hall_id,
    )
    row = cursor.fetchone()
    if row is None:
        return None

    return {
        "session_id": row[0],
        "slot_id": row[1],
        "session_date": row[2].isoformat(),
        "scheduled_start": format_time(row[3]),
        "scheduled_end": format_time(row[4]),
        "actual_start": row[5].isoformat() if row[5] else None,
        "actual_end": row[6].isoformat() if row[6] else None,
        "session_status": row[7],
        "late_cutoff": (
            datetime.combine(row[2], row[3])
            + timedelta(minutes=LATE_GRACE_MINUTES)
        ).isoformat(),
        "local_now": row[14].isoformat(timespec="milliseconds"),
        "offering_id": row[8],
        "course_code": row[9],
        "course_name": row[10],
        "section_code": row[11],
        "instructor_name": row[12],
        "instructor_type": row[13],
        "attendance_count": row[15],
    }


def get_enrolled_student_embeddings(cursor, offering_id: int):
    cursor.execute(
        """
        SELECT p.person_id, fe.embedding, p.full_name, s.student_id
        FROM Enrollments e
        INNER JOIN Students s ON s.student_id = e.student_id
        INNER JOIN People p ON p.person_id = s.person_id
        LEFT JOIN UserAccounts ua ON ua.person_id = p.person_id
        INNER JOIN FaceEmbeddings fe ON fe.person_id = p.person_id
        WHERE e.offering_id = ?
          AND (ua.account_id IS NULL OR ua.is_active = 1)
          AND fe.is_active = 1
          AND fe.model_name = ?
          AND fe.embedding_dimension = ?
        """,
        offering_id,
        embedding_service.model_name,
        embedding_service.expected_dimension,
    )
    return cursor.fetchall()


def has_unique_violation(error: pyodbc.IntegrityError) -> bool:
    message = str(error)
    return "2627" in message or "2601" in message


@router.post("/auth")
def authenticate_terminal(request: TerminalLoginRequest):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        terminal_identifier = request.terminal_code.strip()
        terminal_select = """
            SELECT
                ht.terminal_id,
                ht.hall_id,
                ht.device_key_hash,
                ht.is_active,
                ht.terminal_code,
                lh.hall_name,
                lh.building
            FROM HallTerminals ht
            INNER JOIN LectureHalls lh ON lh.hall_id = ht.hall_id
        """
        cursor.execute(
            terminal_select + " WHERE ht.terminal_code = ?",
            terminal_identifier,
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                terminal_select + " WHERE lh.hall_name = ?",
                terminal_identifier,
            )
            matching_halls = cursor.fetchall()
            if len(matching_halls) > 1:
                raise HTTPException(
                    status_code=409,
                    detail="This hall name is used more than once. Sign in with the terminal code.",
                )
            row = matching_halls[0] if matching_halls else None

        stored_hash = row[2] if row is not None else DUMMY_PASSWORD_HASH
        password_matches = verify_password(request.password, stored_hash)
        if (
            row is None
            or not row[3]
            or not password_matches
        ):
            raise HTTPException(
                status_code=401,
                detail="Invalid hall name or terminal code, or password.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        cursor.execute(
            """
            UPDATE HallTerminals
            SET last_seen = SYSDATETIME()
            WHERE terminal_id = ?
            """,
            row[0],
        )
        connection.commit()

        return {
            "access_token": create_terminal_access_token(row[0], row[1]),
            "token_type": "bearer",
            "expires_in": TERMINAL_TOKEN_LIFETIME_SECONDS,
            "terminal": {
                "terminal_id": row[0],
                "terminal_code": row[4],
                "hall_id": row[1],
                "hall_name": row[5],
                "building": row[6],
            },
        }
    finally:
        connection.close()


@router.get("/me")
def get_terminal_identity(
    terminal: dict = Depends(get_current_terminal),
):
    return terminal


@router.get("/schedule/today")
def get_today_schedule(
    terminal: dict = Depends(get_current_terminal),
):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()

        cursor.execute(
            """
            SELECT
                ts.slot_id,
                co.offering_id,
                c.course_code,
                c.course_name,
                co.section_code,
                ts.start_time,
                ts.end_time,
                p.full_name,
                i.instructor_type,
                ls.session_id,
                ls.session_status,
                CASE WHEN ua.is_active = 1 AND EXISTS (
                    SELECT 1
                    FROM FaceEmbeddings fe
                    WHERE fe.person_id = p.person_id
                      AND fe.is_active = 1
                      AND fe.model_name = ?
                      AND fe.embedding_dimension = ?
                ) THEN 1 ELSE 0 END AS instructor_ready
            FROM TimetableSlots ts
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Courses c ON c.course_id = co.course_id
            INNER JOIN Instructors i ON i.instructor_id = ts.primary_instructor_id
            INNER JOIN InstructorOfferings io
                ON io.offering_id = co.offering_id
               AND io.instructor_id = i.instructor_id
               AND io.instructor_role = i.instructor_type
            INNER JOIN People p ON p.person_id = i.person_id
            LEFT JOIN UserAccounts ua ON ua.person_id = p.person_id
            LEFT JOIN LectureSessions ls
                ON ls.slot_id = ts.slot_id
               AND ls.session_date = ?
            WHERE ts.hall_id = ?
              AND ts.is_active = 1
              AND s.is_active = 1
              AND ? BETWEEN s.start_date AND s.end_date
              AND ts.day_of_week = ?
            ORDER BY ts.start_time
            """,
            embedding_service.model_name,
            embedding_service.expected_dimension,
            local_now.date(),
            terminal["hall_id"],
            local_now.date(),
            timetable_day(local_now.date()),
        )

        items = []
        for row in cursor.fetchall():
            within_slot = row[5] <= local_now.time() < row[6]
            items.append(
                {
                    "slot_id": row[0],
                    "offering_id": row[1],
                    "course_code": row[2],
                    "course_name": row[3],
                    "section_code": row[4],
                    "start_time": format_time(row[5]),
                    "end_time": format_time(row[6]),
                    "instructor_name": row[7],
                    "instructor_type": row[8],
                    "session_id": row[9],
                    "session_status": row[10],
                    "instructor_ready": bool(row[11]),
                    "is_current": within_slot,
                    "can_start": (
                        within_slot
                        and bool(row[11])
                        and row[10] in (None, "Scheduled")
                    ),
                }
            )

        return {
            "items": items,
            "local_date": local_now.date().isoformat(),
            "local_now": local_now.isoformat(timespec="milliseconds"),
        }
    finally:
        connection.close()


@router.get("/sessions/active")
def get_active_session(
    terminal: dict = Depends(get_current_terminal),
):
    connection = get_connection()
    try:
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()

        cursor.execute(
            """
            SELECT TOP (1) ls.session_id
            FROM LectureSessions ls
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            WHERE ts.hall_id = ?
              AND ls.session_date = ?
              AND ls.session_status IN ('Active', 'Scheduled')
            ORDER BY
                CASE WHEN ls.session_status = 'Active' THEN 0 ELSE 1 END,
                ls.actual_start DESC
            """,
            terminal["hall_id"],
            local_now.date(),
        )
        row = cursor.fetchone()
        if row is None:
            return {
                "session": None,
                "local_now": local_now.isoformat(timespec="milliseconds"),
            }

        return {
            "session": session_summary(
                cursor,
                row[0],
                terminal["hall_id"],
            ),
            "local_now": local_now.isoformat(timespec="milliseconds"),
        }
    finally:
        connection.close()


@router.post("/sessions/{session_id}/recognize")
def recognize_session_candidate(
    session_id: int,
    file: UploadFile = File(...),
    terminal: dict = Depends(get_current_terminal),
):
    image_bytes = file.file.read(MAX_IMAGE_SIZE + 1)
    if len(image_bytes) > MAX_IMAGE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="The camera frame exceeds the 8 MB size limit.",
        )
    face_capture = extract_face_capture(image_bytes)
    live_embedding = face_capture.embedding

    connection = get_connection()
    try:
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()

        cursor.execute(
            """
            SELECT
                ls.session_status,
                co.offering_id,
                ls.primary_instructor_id,
                ls.session_date,
                ls.scheduled_end
            FROM LectureSessions ls
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            WHERE ls.session_id = ?
              AND ts.hall_id = ?
              AND ls.session_date = ?
            """,
            session_id,
            terminal["hall_id"],
            local_now.date(),
        )
        session = cursor.fetchone()
        if session is None:
            raise HTTPException(
                status_code=404,
                detail="No open lecture session was found for this hall.",
            )
        if session[0] not in ("Active", "Scheduled"):
            raise HTTPException(
                status_code=409,
                detail="This lecture is no longer open for check-in.",
            )
        if local_now.time() >= session[4]:
            raise HTTPException(
                status_code=409,
                detail="This lecture has ended. Attendance is closed.",
            )

        instructor_rows = []
        if session[0] == "Scheduled":
            cursor.execute(
                """
                SELECT p.person_id, fe.embedding, p.full_name, i.instructor_type
                FROM Instructors i
                INNER JOIN People p ON p.person_id = i.person_id
                INNER JOIN InstructorOfferings io
                    ON io.instructor_id = i.instructor_id
                   AND io.offering_id = ?
                   AND io.instructor_role = i.instructor_type
                INNER JOIN UserAccounts ua
                    ON ua.person_id = p.person_id
                   AND ua.is_active = 1
                INNER JOIN FaceEmbeddings fe ON fe.person_id = p.person_id
                WHERE i.instructor_id = ?
                  AND fe.is_active = 1
                  AND fe.model_name = ?
                  AND fe.embedding_dimension = ?
                """,
                session[1],
                session[2],
                embedding_service.model_name,
                embedding_service.expected_dimension,
            )
            instructor_rows = cursor.fetchall()

        student_rows = get_enrolled_student_embeddings(cursor, session[1])
    finally:
        connection.close()

    def identify_if_clear(rows):
        try:
            return identify_person(
                live_embedding,
                [(row[0], row[1]) for row in rows],
            )
        except HTTPException as error:
            if error.status_code == 409 and error.detail in (
                "No active face registration is available for this person.",
                "Face identity could not be verified. Please try again.",
            ):
                return None
            raise

    instructor_match = identify_if_clear(instructor_rows)
    student_match = identify_if_clear(student_rows)
    if instructor_match and student_match:
        raise HTTPException(
            status_code=409,
            detail="This face matches more than one eligible person. Please retry.",
        )
    if instructor_match:
        row = next(
            row for row in instructor_rows if row[0] == instructor_match["person_id"]
        )
        return {
            "candidate": {
                "person_id": row[0],
                "full_name": row[2],
                "kind": "instructor",
                "instructor_type": row[3],
                "face_box": face_box_payload(face_capture),
            }
        }
    if student_match:
        row = next(
            row for row in student_rows if row[0] == student_match["person_id"]
        )
        return {
            "candidate": {
                "person_id": row[0],
                "full_name": row[2],
                "kind": "student",
                "face_box": face_box_payload(face_capture),
            }
        }
    if not instructor_rows and not student_rows:
        raise HTTPException(
            status_code=409,
            detail=(
                "No active face registrations are available for this course. "
                "Ask an administrator to check course enrollment, instructor "
                "assignment, and face registration."
            ),
        )
    raise HTTPException(
        status_code=409,
        detail=(
            "A face was detected and the image quality is acceptable, but it "
            "did not match an active registration for an enrolled student or "
            "assigned instructor. Check enrollment or assignment and repeat "
            "face registration if needed."
        ),
    )


@router.post("/sessions/{slot_id}/open")
def open_attendance_session(
    slot_id: int,
    terminal: dict = Depends(get_current_terminal),
):
    connection = get_connection()
    try:
        connection.autocommit = False
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])

        cursor.execute(
            "SELECT hall_id FROM LectureHalls WITH (UPDLOCK, HOLDLOCK) WHERE hall_id = ?",
            terminal["hall_id"],
        )
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Lecture hall not found.")

        cursor.execute(
            """
            SELECT
                ts.primary_instructor_id,
                ts.day_of_week,
                ts.start_time,
                ts.end_time,
                co.offering_id,
                s.start_date,
                s.end_date,
                s.is_active
            FROM TimetableSlots ts WITH (UPDLOCK, HOLDLOCK)
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Instructors i ON i.instructor_id = ts.primary_instructor_id
            INNER JOIN InstructorOfferings io WITH (UPDLOCK, HOLDLOCK)
                ON io.offering_id = co.offering_id
               AND io.instructor_id = i.instructor_id
               AND io.instructor_role = i.instructor_type
            WHERE ts.slot_id = ?
              AND ts.hall_id = ?
              AND ts.is_active = 1
            """,
            slot_id,
            terminal["hall_id"],
        )
        slot = cursor.fetchone()
        if slot is None:
            raise HTTPException(
                status_code=404,
                detail="This timetable slot is not assigned to this hall.",
            )
        if (
            not slot[7]
            or not slot[5] <= local_now.date() <= slot[6]
            or slot[1] != timetable_day(local_now.date())
            or not slot[2] <= local_now.time() < slot[3]
        ):
            raise HTTPException(
                status_code=409,
                detail="Attendance can only open during this lecture's scheduled time.",
            )

        cursor.execute(
            """
            SELECT
                session_id,
                session_status,
                primary_instructor_id,
                scheduled_start,
                scheduled_end
            FROM LectureSessions WITH (UPDLOCK, HOLDLOCK)
            WHERE slot_id = ? AND session_date = ?
            """,
            slot_id,
            local_now.date(),
        )
        existing_session = cursor.fetchone()
        if existing_session is not None:
            if (
                existing_session[1] not in ("Active", "Scheduled")
                or existing_session[2] != slot[0]
                or existing_session[3] != slot[2]
                or existing_session[4] != slot[3]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="This lecture session has already ended or no longer matches the timetable.",
                )
            session_id = existing_session[0]
        else:
            cursor.execute(
                """
                INSERT INTO LectureSessions
                    (
                        slot_id,
                        primary_instructor_id,
                        ta_instructor_id,
                        session_date,
                        scheduled_start,
                        scheduled_end,
                        session_status
                    )
                OUTPUT INSERTED.session_id
                VALUES (?, ?, NULL, ?, ?, ?, 'Scheduled')
                """,
                slot_id,
                slot[0],
                local_now.date(),
                slot[2],
                slot[3],
            )
            session_id = cursor.fetchone()[0]

        connection.commit()
        return {
            "session": session_summary(
                cursor,
                session_id,
                terminal["hall_id"],
            )
        }
    except HTTPException:
        connection.rollback()
        raise
    except pyodbc.IntegrityError as error:
        connection.rollback()
        if has_unique_violation(error):
            raise HTTPException(
                status_code=409,
                detail="The attendance session was created by another request. Refresh and retry.",
            ) from error
        raise
    finally:
        connection.close()


@router.post("/sessions/{slot_id}/start", status_code=201)
def start_session(
    slot_id: int,
    file: UploadFile | None = File(default=None),
    lecturer_id: str | None = Form(default=None),
    password: str | None = Form(default=None),
    terminal: dict = Depends(get_current_terminal),
):
    live_embedding = None
    authenticated_person_id = None
    if file is not None:
        image_bytes = file.file.read(MAX_IMAGE_SIZE + 1)
        if len(image_bytes) > MAX_IMAGE_SIZE:
            raise HTTPException(
                status_code=413,
                detail="The camera frame exceeds the 8 MB size limit.",
            )
        live_embedding = extract_embedding(image_bytes)
    elif lecturer_id and password:
        connection = get_connection()
        try:
            cursor = connection.cursor()
            identifier = lecturer_id.strip()
            cursor.execute(
                """
                SELECT TOP (2)
                    p.person_id,
                    ua.password_hash,
                    ua.is_active,
                    r.role_name,
                    i.instructor_type
                FROM Instructors i
                INNER JOIN People p ON p.person_id = i.person_id
                INNER JOIN UserAccounts ua ON ua.person_id = p.person_id
                INNER JOIN Roles r ON r.role_id = ua.role_id
                WHERE p.university_id = ? OR ua.username = ?
                """,
                identifier,
                identifier,
            )
            credential_rows = cursor.fetchall()
        finally:
            connection.close()

        account = credential_rows[0] if len(credential_rows) == 1 else None
        password_hash = (
            account[1] if account is not None else DUMMY_PASSWORD_HASH
        )
        password_matches = verify_password(password, password_hash)
        if (
            account is None
            or not account[2]
            or account[3] != account[4]
            or not password_matches
        ):
            raise HTTPException(
                status_code=403,
                detail="Instructor ID or password is incorrect.",
            )
        authenticated_person_id = int(account[0])
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide a camera frame or lecturer ID and password.",
        )

    connection = get_connection()
    try:
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        cursor.execute(
            """
            SELECT
                ts.slot_id,
                ts.primary_instructor_id,
                ts.day_of_week,
                ts.start_time,
                ts.end_time,
                co.offering_id,
                co.semester_id,
                s.start_date,
                s.end_date,
                s.is_active,
                i.person_id,
                i.instructor_type,
                p.full_name
            FROM TimetableSlots ts
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Instructors i ON i.instructor_id = ts.primary_instructor_id
            INNER JOIN People p ON p.person_id = i.person_id
            WHERE ts.slot_id = ?
              AND ts.hall_id = ?
              AND ts.is_active = 1
            """,
            slot_id,
            terminal["hall_id"],
        )
        slot = cursor.fetchone()
        if slot is None:
            raise HTTPException(
                status_code=404,
                detail="This timetable slot is not assigned to this hall.",
            )
        if (
            not slot[9]
            or not slot[7] <= local_now.date() <= slot[8]
            or slot[2] != timetable_day(local_now.date())
        ):
            raise HTTPException(
                status_code=409,
                detail="This slot is not scheduled for today in the active semester.",
            )
        if not slot[3] <= local_now.time() < slot[4]:
            raise HTTPException(
                status_code=409,
                detail="This lecture can only be started during its scheduled time.",
            )

        cursor.execute(
            """
            SELECT 1
            FROM InstructorOfferings io
            WHERE io.offering_id = ?
              AND io.instructor_id = ?
              AND io.instructor_role = ?
            """,
            slot[5],
            slot[1],
            slot[11],
        )
        if cursor.fetchone() is None:
            raise HTTPException(
                status_code=409,
                detail="The scheduled instructor is not assigned to this offering.",
            )

        cursor.execute(
            """
            SELECT is_active
            FROM UserAccounts
            WHERE person_id = ?
            """,
            slot[10],
        )
        account = cursor.fetchone()
        if account is None or not account[0]:
            raise HTTPException(
                status_code=409,
                detail="The scheduled instructor account is inactive.",
            )

        instructor_embeddings = []
        if live_embedding is not None:
            cursor.execute(
                """
                SELECT p.person_id, fe.embedding
                FROM Instructors i
                INNER JOIN People p ON p.person_id = i.person_id
                INNER JOIN UserAccounts ua
                    ON ua.person_id = p.person_id
                   AND ua.is_active = 1
                INNER JOIN FaceEmbeddings fe ON fe.person_id = p.person_id
                WHERE fe.is_active = 1
                  AND fe.model_name = ?
                  AND fe.embedding_dimension = ?
                """,
                embedding_service.model_name,
                embedding_service.expected_dimension,
            )
            instructor_embeddings = cursor.fetchall()
    finally:
        connection.close()

    if live_embedding is not None:
        matched = identify_person(live_embedding, instructor_embeddings)
        authenticated_person_id = matched["person_id"]
    if authenticated_person_id != slot[10]:
        raise HTTPException(
            status_code=403,
            detail=(
                "The authenticated instructor is not assigned to this lecture."
                if file is None
                else "The recognized instructor is not assigned to this lecture."
            ),
        )

    connection = get_connection()
    try:
        connection.autocommit = False
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()
        cursor.execute(
            "SELECT hall_id FROM LectureHalls WITH (UPDLOCK, HOLDLOCK) WHERE hall_id = ?",
            terminal["hall_id"],
        )
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Lecture hall not found.")

        cursor.execute(
            """
            SELECT
                ts.primary_instructor_id,
                ts.day_of_week,
                ts.start_time,
                ts.end_time,
                co.semester_id,
                s.start_date,
                s.end_date,
                s.is_active,
                ts.offering_id,
                i.person_id,
                i.instructor_type,
                io.instructor_role
            FROM TimetableSlots ts WITH (UPDLOCK, HOLDLOCK)
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            INNER JOIN Semesters s ON s.semester_id = co.semester_id
            INNER JOIN Instructors i ON i.instructor_id = ts.primary_instructor_id
            INNER JOIN InstructorOfferings io
                ON io.offering_id = co.offering_id
               AND io.instructor_id = i.instructor_id
               AND io.instructor_role = i.instructor_type
            INNER JOIN UserAccounts ua
                ON ua.person_id = i.person_id
               AND ua.is_active = 1
            WHERE ts.slot_id = ?
              AND ts.hall_id = ?
              AND ts.is_active = 1
            """,
            slot_id,
            terminal["hall_id"],
        )
        current_slot = cursor.fetchone()
        if (
            current_slot is None
            or current_slot[0] != slot[1]
            or not current_slot[7]
            or current_slot[8] != slot[5]
            or current_slot[9] != slot[10]
            or current_slot[10] != slot[11]
            or current_slot[11] != slot[11]
            or not current_slot[5] <= local_now.date() <= current_slot[6]
            or current_slot[1] != timetable_day(local_now.date())
            or not current_slot[2] <= local_now.time() < current_slot[3]
        ):
            raise HTTPException(
                status_code=409,
                detail="The timetable slot changed or is no longer available.",
            )

        cursor.execute(
            "SELECT instructor_id FROM Instructors WITH (UPDLOCK, HOLDLOCK) WHERE instructor_id = ?",
            slot[1],
        )
        if cursor.fetchone() is None:
            raise HTTPException(
                status_code=409,
                detail="The assigned instructor is no longer available.",
            )
        cursor.execute(
            """
            SELECT
                session_id,
                session_status,
                primary_instructor_id,
                scheduled_start,
                scheduled_end
            FROM LectureSessions WITH (UPDLOCK, HOLDLOCK)
            WHERE slot_id = ? AND session_date = ?
            """,
            slot_id,
            local_now.date(),
        )
        existing_session = cursor.fetchone()

        if existing_session is not None:
            if existing_session[1] == "Active":
                if existing_session[2] != slot[1]:
                    raise HTTPException(
                        status_code=409,
                        detail="The active session belongs to a different instructor.",
                    )
                connection.commit()
                return {
                    "message": "The lecture session is already active.",
                    "session": session_summary(
                        cursor,
                        existing_session[0],
                        terminal["hall_id"],
                    ),
                }
            if existing_session[1] != "Scheduled":
                raise HTTPException(
                    status_code=409,
                    detail="This lecture session has already ended or was cancelled.",
                )
            if (
                existing_session[2] != slot[1]
                or existing_session[3] != slot[3]
                or existing_session[4] != slot[4]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="The scheduled session no longer matches the timetable.",
                )

        cursor.execute(
            """
            SELECT ls.session_id
            FROM LectureSessions ls WITH (UPDLOCK, HOLDLOCK)
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            WHERE ts.hall_id = ?
              AND ls.session_date = ?
              AND ls.session_status = 'Active'
              AND ls.slot_id <> ?
            """,
            terminal["hall_id"],
            local_now.date(),
            slot_id,
        )
        if cursor.fetchone() is not None:
            raise HTTPException(
                status_code=409,
                detail="Another lecture session is already active in this hall.",
            )

        cursor.execute(
            """
            SELECT TOP (1) ls.session_id
            FROM LectureSessions ls WITH (UPDLOCK, HOLDLOCK)
            WHERE ls.primary_instructor_id = ?
              AND ls.session_date = ?
              AND ls.session_status = 'Active'
              AND ls.slot_id <> ?
            """,
            slot[1],
            local_now.date(),
            slot_id,
        )
        if cursor.fetchone() is not None:
            raise HTTPException(
                status_code=409,
                detail="This instructor already has another active lecture session.",
            )

        if existing_session is None:
            cursor.execute(
                """
                INSERT INTO LectureSessions
                    (
                        slot_id,
                        primary_instructor_id,
                        ta_instructor_id,
                        session_date,
                        scheduled_start,
                        scheduled_end,
                        actual_start,
                        session_status
                    )
                OUTPUT INSERTED.session_id
                VALUES (?, ?, NULL, ?, ?, ?, SYSDATETIME(), 'Active')
                """,
                slot_id,
                slot[1],
                local_now.date(),
                slot[3],
                slot[4],
            )
            session_id = cursor.fetchone()[0]
        else:
            session_id = existing_session[0]
            cursor.execute(
                """
                UPDATE LectureSessions
                SET actual_start = SYSDATETIME(),
                    session_status = 'Active'
                WHERE session_id = ?
                """,
                session_id,
            )

        connection.commit()
        return {
            "message": "Lecture session started.",
            "session": session_summary(
                cursor,
                session_id,
                terminal["hall_id"],
            ),
        }
    except HTTPException:
        connection.rollback()
        raise
    except pyodbc.IntegrityError as error:
        connection.rollback()
        if has_unique_violation(error):
            raise HTTPException(
                status_code=409,
                detail="This lecture session has already been created.",
            ) from error
        raise
    finally:
        connection.close()


@router.post("/sessions/{session_id}/attendance")
def record_student_attendance(
    session_id: int,
    file: UploadFile = File(...),
    expected_person_id: int = Form(...),
    terminal: dict = Depends(get_current_terminal),
):
    image_bytes = file.file.read(MAX_IMAGE_SIZE + 1)
    if len(image_bytes) > MAX_IMAGE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="The camera frame exceeds the 8 MB size limit.",
        )
    live_embedding = extract_embedding(image_bytes)

    connection = get_connection()
    try:
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()

        cursor.execute(
            """
            SELECT ls.session_status, co.offering_id
            FROM LectureSessions ls
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            WHERE ls.session_id = ?
              AND ts.hall_id = ?
              AND ls.session_date = ?
            """,
            session_id,
            terminal["hall_id"],
            local_now.date(),
        )
        session = cursor.fetchone()
        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Active lecture session not found for this hall.",
            )
        if session[0] not in ("Active", "Scheduled"):
            raise HTTPException(
                status_code=409,
                detail="Attendance is not open for this lecture.",
            )

        student_rows = get_enrolled_student_embeddings(cursor, session[1])
    finally:
        connection.close()

    matched = identify_person(live_embedding, [
        (row[0], row[1]) for row in student_rows
    ])
    if matched["person_id"] != expected_person_id:
        raise HTTPException(
            status_code=409,
            detail="The face changed during confirmation. Please retry the check-in.",
        )
    matched_student = next(
        (row for row in student_rows if row[0] == matched["person_id"]),
        None,
    )
    if matched_student is None:
        raise HTTPException(
            status_code=409,
            detail="The recognized student is not enrolled in this course.",
        )

    connection = get_connection()
    try:
        connection.autocommit = False
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()
        cursor.execute(
            """
            SELECT
                ls.session_status,
                ls.session_date,
                ls.scheduled_start,
                ls.scheduled_end,
                co.offering_id
            FROM LectureSessions ls WITH (UPDLOCK, HOLDLOCK)
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            INNER JOIN CourseOfferings co ON co.offering_id = ts.offering_id
            WHERE ls.session_id = ?
              AND ts.hall_id = ?
              AND ls.session_date = ?
            """,
            session_id,
            terminal["hall_id"],
            local_now.date(),
        )
        current_session = cursor.fetchone()
        if (
            current_session is None
            or current_session[0] not in ("Active", "Scheduled")
        ):
            raise HTTPException(
                status_code=409,
                detail="This lecture session is no longer open for attendance.",
            )

        cursor.execute(
            """
            SELECT attendance_id, attendance_status
            FROM StudentAttendance WITH (UPDLOCK, HOLDLOCK)
            WHERE session_id = ? AND student_id = ?
            """,
            session_id,
            matched_student[3],
        )
        existing_attendance = cursor.fetchone()
        if (
            existing_attendance is not None
            and existing_attendance[1] != "Absent"
        ):
            raise HTTPException(
                status_code=409,
                detail="Attendance has already been recorded for this student.",
            )

        cursor.execute(
            """
            SELECT 1
            FROM Enrollments
            WHERE student_id = ? AND offering_id = ?
            """,
            matched_student[3],
            current_session[4],
        )
        if cursor.fetchone() is None:
            raise HTTPException(
                status_code=409,
                detail="The recognized student is no longer enrolled in this course.",
            )

        local_now = get_local_now(cursor)
        if (
            local_now.date() != current_session[1]
            or local_now.time() >= current_session[3]
        ):
            cursor.execute(
                """
                UPDATE LectureSessions
                SET session_status = 'Completed',
                    actual_end = CASE
                        WHEN actual_start IS NULL THEN NULL
                        ELSE DATEADD(
                            SECOND,
                            DATEDIFF(SECOND, CONVERT(time, '00:00:00'), scheduled_end),
                            CAST(session_date AS DATETIME2)
                        )
                    END
                WHERE session_id = ?
                  AND session_status IN ('Active', 'Scheduled')
                """,
                session_id,
            )
            connection.commit()
            raise HTTPException(
                status_code=409,
                detail="This lecture has ended. Attendance is closed.",
            )
        late_cutoff = datetime.combine(
            current_session[1],
            current_session[2],
        ) + timedelta(minutes=LATE_GRACE_MINUTES)
        attendance_status = (
            "Late" if local_now > late_cutoff else "Present"
        )
        if existing_attendance is None:
            cursor.execute(
                """
                INSERT INTO StudentAttendance
                    (session_id, student_id, check_in_time, attendance_status)
                OUTPUT INSERTED.attendance_id
                VALUES (?, ?, ?, ?)
                """,
                session_id,
                matched_student[3],
                local_now,
                attendance_status,
            )
            attendance_id = cursor.fetchone()[0]
        else:
            attendance_id = existing_attendance[0]
            cursor.execute(
                """
                UPDATE StudentAttendance
                SET check_in_time = ?,
                    attendance_status = ?,
                    verification_method = 'FaceRecognition',
                    recorded_at = SYSDATETIME()
                WHERE attendance_id = ?
                """,
                local_now,
                attendance_status,
                attendance_id,
            )
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM StudentAttendance
            WHERE session_id = ?
              AND attendance_status IN ('Present', 'Late')
            """,
            session_id,
        )
        attendance_count = cursor.fetchone()[0]
        connection.commit()
        return {
            "attendance_id": attendance_id,
            "student_name": matched_student[2],
            "attendance_status": attendance_status,
            "attendance_count": attendance_count,
            "message": (
                "Attendance recorded as late."
                if attendance_status == "Late"
                else "Attendance recorded."
            ),
        }
    except HTTPException:
        connection.rollback()
        raise
    except pyodbc.IntegrityError as error:
        connection.rollback()
        if has_unique_violation(error):
            raise HTTPException(
                status_code=409,
                detail="Attendance has already been recorded for this student.",
            ) from error
        raise
    finally:
        connection.close()


@router.post("/sessions/{session_id}/end")
def end_session(
    session_id: int,
    terminal: dict = Depends(get_current_terminal),
):
    connection = get_connection()
    try:
        connection.autocommit = False
        cursor = connection.cursor()
        local_now = get_local_now(cursor)
        expire_sessions(cursor, local_now, terminal["hall_id"])
        connection.commit()
        cursor.execute(
            """
            SELECT hall_id FROM LectureHalls WITH (UPDLOCK, HOLDLOCK)
            WHERE hall_id = ?
            """,
            terminal["hall_id"],
        )
        cursor.fetchone()

        cursor.execute(
            """
            SELECT ls.session_status
            FROM LectureSessions ls WITH (UPDLOCK, HOLDLOCK)
            INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
            WHERE ls.session_id = ? AND ts.hall_id = ?
            """,
            session_id,
            terminal["hall_id"],
        )
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Lecture session not found for this hall.",
            )
        if row[0] != "Active":
            connection.commit()
            return {
                "message": "The lecture session has already ended.",
                "session": session_summary(cursor, session_id, terminal["hall_id"]),
            }

        cursor.execute(
            """
            UPDATE LectureSessions
            SET session_status = 'Completed',
                actual_end = SYSDATETIME()
            WHERE session_id = ?
            """,
            session_id,
        )
        connection.commit()
        return {
            "message": "Lecture session ended.",
            "session": session_summary(cursor, session_id, terminal["hall_id"]),
        }
    except HTTPException:
        connection.rollback()
        raise
    finally:
        connection.close()

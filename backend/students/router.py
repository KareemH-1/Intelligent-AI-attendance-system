
from fastapi import APIRouter, HTTPException, Query
import pyodbc

from database import get_connection
from students.schemas import (
    StudentCreate,
    StudentUpdate,
    StudentEnrollmentCreate,
)


router = APIRouter(
    prefix="/students",
    tags=["Students"]
)


def row_to_student(row):
    return {
        "student_id": row[0],
        "person_id": row[1],
        "university_id": row[2],
        "full_name": row[3],
        "email": row[4],
        "department": row[5],
        "academic_year": row[6]
    }


def is_unique_violation(error):
    message = str(error)
    return "2627" in message or "2601" in message


def get_student_query():
    return """
        SELECT
            s.student_id,
            p.person_id,
            p.university_id,
            p.full_name,
            p.email,
            s.department,
            s.academic_year
        FROM Students s
        INNER JOIN People p
            ON s.person_id = p.person_id
    """


@router.get("")
def get_students(
    search: str = Query(default="", max_length=150)
):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        query = get_student_query()

        if search.strip():
            query += """
                WHERE
                    p.university_id LIKE ?
                    OR p.full_name LIKE ?
                    OR p.email LIKE ?
                    OR s.department LIKE ?
            """

            search_value = f"%{search.strip()}%"

            cursor.execute(
                query + " ORDER BY p.full_name",
                search_value,
                search_value,
                search_value,
                search_value
            )
        else:
            cursor.execute(query + " ORDER BY p.full_name")

        rows = cursor.fetchall()

        return [row_to_student(row) for row in rows]

    finally:
        connection.close()


@router.get("/next-university-id")
def get_next_university_id():
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT
                CASE
                    WHEN NOT EXISTS (
                        SELECT 1 FROM People
                    )
                    THEN CONVERT(BIGINT, IDENT_SEED('dbo.People'))
                    ELSE CONVERT(
                        BIGINT,
                        IDENT_CURRENT('dbo.People')
                        + IDENT_INCR('dbo.People')
                    )
                END
        """)

        next_id = cursor.fetchone()[0]

        return {
            "university_id": str(next_id)
        }

    finally:
        connection.close()
        
@router.get("/{student_id}")
def get_student(student_id: int):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        query = get_student_query() + """
            WHERE s.student_id = ?
        """

        cursor.execute(query, student_id)

        row = cursor.fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Student not found."
            )

        return row_to_student(row)

    finally:
        connection.close()


@router.post("", status_code=201)
def create_student(student: StudentCreate):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            INSERT INTO People
                (university_id, full_name, email)
            OUTPUT INSERTED.person_id
            VALUES (?, ?, ?)
        """,
            student.university_id.strip(),
            student.full_name.strip(),
            student.email.strip() if student.email else None
        )

        person_id = cursor.fetchone()[0]

        cursor.execute("""
            INSERT INTO Students
                (person_id, department, academic_year)
            OUTPUT INSERTED.student_id
            VALUES (?, ?, ?)
        """,
            person_id,
            student.department.strip(),
            student.academic_year
        )

        student_id = cursor.fetchone()[0]

        connection.commit()

        return {
            "message": "Student registered successfully.",
            "student_id": student_id,
            "person_id": person_id
        }

    except pyodbc.IntegrityError as error:
        connection.rollback()

        if is_unique_violation(error):
            raise HTTPException(
                status_code=409,
                detail="University ID or email already exists."
            )

        raise HTTPException(
            status_code=400,
            detail="Unable to register student. Please check the submitted information."
        )

    finally:
        connection.close()


@router.put("/{student_id}")
def update_student(student_id: int, student: StudentUpdate):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT person_id
            FROM Students
            WHERE student_id = ?
        """, student_id)

        row = cursor.fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Student not found."
            )

        person_id = row[0]

        cursor.execute("""
            UPDATE People
            SET
                university_id = ?,
                full_name = ?,
                email = ?
            WHERE person_id = ?
        """,
            student.university_id.strip(),
            student.full_name.strip(),
            student.email.strip() if student.email else None,
            person_id
        )

        cursor.execute("""
            UPDATE Students
            SET
                department = ?,
                academic_year = ?
            WHERE student_id = ?
        """,
            student.department.strip(),
            student.academic_year,
            student_id
        )

        connection.commit()

        return {
            "message": "Student updated successfully."
        }

    except pyodbc.IntegrityError as error:
        connection.rollback()

        if is_unique_violation(error):
            raise HTTPException(
                status_code=409,
                detail="University ID or email already exists."
            )

        raise HTTPException(
            status_code=400,
            detail="Unable to update student information."
        )

    finally:
        connection.close()


@router.get("/{student_id}/offerings")
def get_student_offerings(
    student_id: int,
    semester_id: int = Query(gt=0),
    search: str = Query(default="", max_length=150),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        search = search.strip()

        cursor.execute("""
            SELECT
                co.offering_id,
                c.course_code,
                c.course_name,
                co.section_code,
                CASE WHEN e.enrollment_id IS NULL
                     THEN CONVERT(BIT, 0)
                     ELSE CONVERT(BIT, 1)
                END AS is_enrolled
            FROM CourseOfferings co
            INNER JOIN Courses c ON c.course_id = co.course_id
            LEFT JOIN Enrollments e
                ON e.offering_id = co.offering_id
               AND e.student_id = ?
            WHERE co.semester_id = ?
              AND (
                    ? = ''
                    OR c.course_code LIKE ?
                    OR c.course_name LIKE ?
                    OR co.section_code LIKE ?
                  )
            ORDER BY c.course_code, co.section_code
            OFFSET ? ROWS
            FETCH NEXT ? ROWS ONLY
        """,
            student_id,
            semester_id,
            search,
            f"%{search}%",
            f"%{search}%",
            f"%{search}%",
            offset,
            limit,
        )

        items = [
            {
                "offering_id": row[0],
                "course_code": row[1],
                "course_name": row[2],
                "section_code": row[3],
                "is_enrolled": bool(row[4]),
            }
            for row in cursor.fetchall()
        ]

        cursor.execute("""
            SELECT COUNT(*)
            FROM CourseOfferings co
            INNER JOIN Courses c ON c.course_id = co.course_id
            WHERE co.semester_id = ?
              AND (
                    ? = ''
                    OR c.course_code LIKE ?
                    OR c.course_name LIKE ?
                    OR co.section_code LIKE ?
                  )
        """,
            semester_id,
            search,
            f"%{search}%",
            f"%{search}%",
            f"%{search}%",
        )
        total = cursor.fetchone()[0]

        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(items) < total,
        }

    finally:
        connection.close()


@router.post("/{student_id}/offerings", status_code=201)
def register_student_for_offering(
    student_id: int,
    enrollment: StudentEnrollmentCreate,
):
    connection = get_connection()

    try:
        cursor = connection.cursor()

        cursor.execute("""
            SELECT 1
            FROM Students
            WHERE student_id = ?
        """, student_id)
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Student not found.")

        cursor.execute("""
            SELECT 1
            FROM CourseOfferings
            WHERE offering_id = ?
        """, enrollment.offering_id)
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Course offering not found.")

        cursor.execute("""
            INSERT INTO Enrollments (student_id, offering_id)
            OUTPUT INSERTED.enrollment_id
            VALUES (?, ?)
        """, student_id, enrollment.offering_id)
        enrollment_id = cursor.fetchone()[0]
        connection.commit()

        return {
            "message": "Student registered for the course successfully.",
            "enrollment_id": enrollment_id,
        }

    except HTTPException:
        connection.rollback()
        raise

    except pyodbc.IntegrityError:
        connection.rollback()
        raise HTTPException(
            status_code=409,
            detail="This student is already registered for the course offering.",
        )

    finally:
        connection.close()


@router.delete("/{student_id}/offerings/{offering_id}")
def unregister_student_from_offering(
    student_id: int,
    offering_id: int,
):
    connection = get_connection()

    try:
        cursor = connection.cursor()
        cursor.execute("""
            DELETE FROM Enrollments
            WHERE student_id = ? AND offering_id = ?
        """, student_id, offering_id)

        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Student course registration not found.",
            )

        connection.commit()
        return {"message": "Student removed from the course successfully."}

    except HTTPException:
        connection.rollback()
        raise

    finally:
        connection.close()


@router.delete("/{student_id}")
def delete_student(student_id: int):
    connection = get_connection()

    try:
        connection.autocommit = False
        cursor = connection.cursor()

        cursor.execute("""
            SELECT person_id
            FROM Students WITH (UPDLOCK, HOLDLOCK)
            WHERE student_id = ?
        """, student_id)

        row = cursor.fetchone()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Student not found."
            )

        person_id = row[0]

        cursor.execute("""
            DELETE FROM StudentAttendance
            WHERE student_id = ?
        """, student_id)

        cursor.execute("""
            DELETE FROM Enrollments
            WHERE student_id = ?
        """, student_id)

        cursor.execute("""
            DELETE FROM Students
            WHERE student_id = ?
        """, student_id)

        cursor.execute("""
            IF NOT EXISTS (
                SELECT 1
                FROM Instructors
                WHERE person_id = ?
            )
            BEGIN
                DELETE FROM FaceEmbeddings
                WHERE person_id = ?;

                DELETE FROM UserAccounts
                WHERE person_id = ?;

                DELETE FROM People
                WHERE person_id = ?;
            END
        """, person_id, person_id, person_id, person_id)

        connection.commit()

        return {
            "message": "Student, enrollments, attendance records, and related face data deleted successfully."
        }

    except HTTPException:
        connection.rollback()
        raise

    except pyodbc.IntegrityError as error:
        connection.rollback()

        if "547" in str(error):
            raise HTTPException(
                status_code=409,
                detail=(
                    "The student has linked records that could not be removed. "
                    "No data was deleted."
                )
            )

        raise HTTPException(
            status_code=400,
            detail="Unable to delete student."
        )

    finally:
        connection.close()

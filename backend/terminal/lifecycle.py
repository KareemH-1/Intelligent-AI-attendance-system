import asyncio
from contextlib import asynccontextmanager, suppress
import logging

from database import get_connection


logger = logging.getLogger(__name__)


def expire_sessions(cursor, local_now, hall_id=None) -> None:
    cursor.execute(
        """
        UPDATE ls
        SET
            session_status = 'Completed',
            actual_end = CASE
                WHEN ls.actual_start IS NULL THEN NULL
                ELSE DATEADD(
                    SECOND,
                    DATEDIFF(SECOND, CONVERT(time, '00:00:00'), ls.scheduled_end),
                    CAST(ls.session_date AS DATETIME2)
                )
            END
        FROM LectureSessions ls
        INNER JOIN TimetableSlots ts ON ts.slot_id = ls.slot_id
        WHERE ls.session_status IN ('Active', 'Scheduled')
          AND (? IS NULL OR ts.hall_id = ?)
          AND (
                ls.session_date < ?
                OR (
                    ls.session_date = ?
                    AND ls.scheduled_end <= ?
                )
              )
        """,
        hall_id,
        hall_id,
        local_now.date(),
        local_now.date(),
        local_now.time(),
    )


def complete_expired_sessions() -> None:
    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT SYSDATETIME()")
        local_now = cursor.fetchone()[0]
        expire_sessions(cursor, local_now)
        connection.commit()
    finally:
        connection.close()


async def run_session_completion_worker() -> None:
    while True:
        try:
            await asyncio.to_thread(complete_expired_sessions)
        except Exception:
            logger.exception("Failed to complete expired lecture sessions.")
        await asyncio.sleep(30)


@asynccontextmanager
async def terminal_lifespan(app):
    task = asyncio.create_task(run_session_completion_worker())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt

from auth.security import decode_terminal_access_token
from database import get_connection


terminal_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_terminal(
    credentials: HTTPAuthorizationCredentials | None = Depends(terminal_bearer_scheme),
) -> dict:
    unauthorized = HTTPException(
        status_code=401,
        detail="Terminal authentication is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    try:
        claims = decode_terminal_access_token(credentials.credentials)
        terminal_id = int(claims["terminal_id"])
        hall_id = int(claims["hall_id"])
    except (jwt.JWTError, KeyError, TypeError, ValueError):
        raise unauthorized

    connection = get_connection()
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT
                ht.terminal_id,
                ht.hall_id,
                ht.terminal_code,
                ht.is_active,
                lh.hall_name,
                lh.building
            FROM HallTerminals ht
            INNER JOIN LectureHalls lh ON lh.hall_id = ht.hall_id
            WHERE ht.terminal_id = ?
            """,
            terminal_id,
        )
        row = cursor.fetchone()
        if row is None or not row[3] or row[1] != hall_id:
            raise unauthorized

        cursor.execute(
            """
            UPDATE HallTerminals
            SET last_seen = SYSDATETIME()
            WHERE terminal_id = ?
            """,
            terminal_id,
        )
        connection.commit()

        return {
            "terminal_id": row[0],
            "hall_id": row[1],
            "terminal_code": row[2],
            "hall_name": row[4],
            "building": row[5],
        }
    finally:
        connection.close()

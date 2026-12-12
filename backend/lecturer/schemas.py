from typing import Literal

from pydantic import BaseModel


class AttendanceCorrectionRequest(BaseModel):
    attendance_status: Literal["Present", "Late", "Absent"]

from pydantic import BaseModel, Field


class TerminalLoginRequest(BaseModel):
    terminal_code: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=255)

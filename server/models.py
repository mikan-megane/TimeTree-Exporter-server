"""Pydantic models for the TimeTree Exporter web server."""

from pydantic import BaseModel


class CalendarInfo(BaseModel):
    """Calendar information model."""

    id: int
    name: str
    code: str

    class Config:
        """Pydantic config."""

        from_attributes = True


class UserContext(BaseModel):
    """User authentication context."""

    email: str
    session_id: str
    calendars: list[CalendarInfo] | None = None


class HealthResponse(BaseModel):
    """Health check response."""

    service: str
    version: str
    status: str


class ErrorResponse(BaseModel):
    """Error response model."""

    detail: str

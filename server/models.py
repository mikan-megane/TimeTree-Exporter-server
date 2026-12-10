"""Pydantic models for the TimeTree Exporter web server."""

from pydantic import BaseModel, ConfigDict, Field


class CalendarInfo(BaseModel):
    """Calendar information model."""

    id: int
    name: str
    code: str

    model_config = ConfigDict(from_attributes=True)


class UserContext(BaseModel):
    """User authentication context."""

    email: str
    session_id: str
    # Kept in memory only, so the session can be renewed within a request.
    password: str = Field(default="", exclude=True, repr=False)
    calendars: list[CalendarInfo] | None = None


class HealthResponse(BaseModel):
    """Health check response."""

    service: str
    version: str
    status: str


class ErrorResponse(BaseModel):
    """Error response model."""

    detail: str

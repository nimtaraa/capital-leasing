from pydantic import BaseModel, Field


class CallTurnRequest(BaseModel):
    uuid: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    file: str = Field(min_length=1, max_length=4096)


class CallTurnResponse(BaseModel):
    status: str
    audio_path: str | None = None
    actions: list[dict] = Field(default_factory=list)


class TextTurnRequest(BaseModel):
    session: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    text: str = Field(min_length=1, max_length=1000, pattern=r'\S')

from datetime import date, time
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / '.env',
        env_file_encoding='utf-8', extra='ignore',
    )
    sinhala_api_key: str = Field(default='', repr=False)
    gemini_api_key: str = Field(default='', repr=False)
    gemini_model: str = ''
    sinhala_base_url: str = 'https://213-199-53-2.sslip.io/v1'
    recording_dir: Path = Path('/tmp/sv/rec')
    tts_dir: Path = Path('/tmp/sv/tts')
    database_path: Path = Path('runtime/demo.sqlite3')
    ffmpeg_bin: str = 'ffmpeg'
    turn_timeout_seconds: float = Field(default=60, gt=0)
    request_timeout_seconds: float = Field(default=25, gt=0)
    max_recording_bytes: int = Field(default=2_000_000, ge=8000)
    history_turns: int = Field(default=10, ge=1, le=100)
    session_ttl_seconds: int = Field(default=1800, ge=1)
    max_sessions: int = Field(default=100, ge=1)
    office_open: str = ''
    office_close: str = ''
    office_weekdays: str = '0,1,2,3,4'
    office_holidays: str = ''
    demo_leases_enabled: bool = False

    @model_validator(mode='after')
    def validate_hours(self):
        if bool(self.office_open) != bool(self.office_close):
            raise ValueError('Set both OFFICE_OPEN and OFFICE_CLOSE, or neither')
        if self.office_open:
            opening = time.fromisoformat(self.office_open)
            closing = time.fromisoformat(self.office_close)
            if opening >= closing or opening.tzinfo or closing.tzinfo:
                raise ValueError('Office hours must be same-day local opening < closing')
        if not all(day.strip() in {'0', '1', '2', '3', '4', '5', '6'}
                   for day in self.office_weekdays.split(',')):
            raise ValueError('OFFICE_WEEKDAYS must contain comma-separated values 0 to 6')
        for value in self.office_holidays.split(','):
            if value.strip():
                date.fromisoformat(value.strip())
        return self

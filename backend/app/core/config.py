from datetime import date, time
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / '.env',
        env_file_encoding='utf-8',
        extra='ignore',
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

    database_url: str = Field(default='', repr=False)
    database_pool_size: int = Field(5, ge=1, le=50)
    embedding_model: str = 'gemini-embedding-2'
    embedding_dimension: int = Field(768, ge=768, le=768)
    knowledge_enabled: bool = False
    knowledge_expiry_days: int = Field(365, ge=1, le=1825)
    knowledge_sensitive_days: int = Field(7, ge=1, le=7)
    knowledge_reviewer: str = Field('Admin', min_length=2, max_length=80)
    knowledge_top_k: int = Field(5, ge=1, le=15)
    knowledge_min_score: float = Field(0.65, ge=0, le=1)
    knowledge_chunk_size: int = Field(400, ge=100, le=800)
    knowledge_chunk_overlap: int = Field(60, ge=0, le=99)
    knowledge_refresh_enabled: bool = False
    knowledge_allowed_domains: str = 'www.capitalleasing.lk,capitalleasing.lk'
    crawl_pages: int = Field(80, ge=1, le=500)
    crawl_depth: int = Field(3, ge=0, le=6)
    crawl_delay: float = Field(1, ge=0.5)
    max_tool_rounds: int = Field(3, ge=1, le=5)
    max_tool_calls: int = Field(4, ge=1, le=8)
    max_tool_argument_length: int = Field(2048, ge=128, le=8192)
    tool_timeout_seconds: float = Field(3, gt=0)
    human_transfer_enabled: bool = False
    transfer_general_extension: str = ''
    transfer_leasing_extension: str = ''
    transfer_auto_loan_extension: str = ''
    transfer_fixed_deposit_extension: str = ''
    admin_api_key: str = Field(default='', repr=False)
    internal_api_key: str = Field(default='', repr=False)
    conversation_retention_days: int = Field(7, ge=1)
    debug_agent_responses: bool = False

    @model_validator(mode='after')
    def validate_hours(self):
        if bool(self.office_open) != bool(self.office_close):
            raise ValueError('Set both OFFICE_OPEN and OFFICE_CLOSE, or neither')
        if self.office_open:
            opening = time.fromisoformat(self.office_open)
            closing = time.fromisoformat(self.office_close)
            if opening >= closing or opening.tzinfo or closing.tzinfo:
                raise ValueError('Office hours must be same-day local opening < closing')
        if not all(
            day.strip() in {'0', '1', '2', '3', '4', '5', '6'} for day in self.office_weekdays.split(',')
        ):
            raise ValueError('OFFICE_WEEKDAYS must contain comma-separated values 0 to 6')
        for value in self.office_holidays.split(','):
            if value.strip():
                date.fromisoformat(value.strip())
        return self

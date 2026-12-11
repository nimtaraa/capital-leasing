from dataclasses import dataclass

from fastapi import Request
import httpx

from app.audio.cache import AudioCache
from app.core.config import Settings
from app.providers.brain.gemini import GeminiBrainProvider
from app.providers.speech.sinhala import SinhalaSpeechProvider
from app.repositories.conversations import MemoryConversations
from app.repositories.leases import SQLiteDemoLeases
from app.services.calls import CallService
from app.services.leases import LeaseService
from app.services.office import OfficeService


@dataclass
class Services:
    calls: CallService
    office: OfficeService
    leases: LeaseService | None
    audio: AudioCache


def build_services(settings: Settings, client: httpx.AsyncClient) -> Services:
    speech = SinhalaSpeechProvider(settings, client)
    brain = GeminiBrainProvider(settings, client)
    history = MemoryConversations(settings.history_turns, settings.session_ttl_seconds, settings.max_sessions)
    audio = AudioCache(settings.tts_dir, settings.ffmpeg_bin, speech)
    office = OfficeService(settings)
    leases = None
    if settings.demo_leases_enabled:
        repository = SQLiteDemoLeases(settings.database_path)
        repository.initialize()
        leases = LeaseService(repository)
    calls = CallService(settings, speech, brain, history, audio, office)
    return Services(calls, office, leases, audio)


def get_services(request: Request) -> Services:
    return request.app.state.services

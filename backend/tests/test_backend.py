import asyncio
from io import BytesIO
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import shutil
import wave
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import httpx

from app.core.config import Settings
from app.audio.cache import AudioCache
from app.core.errors import InvalidRecording, ProviderError
from app.dependencies import Services
from app.main import create_app
from app.models.call import TurnStatus
from app.prompts.fixed import FALLBACK
from app.providers.brain.gemini import GeminiBrainProvider
from app.providers.speech.sinhala import SinhalaSpeechProvider, retry_delay
from app.repositories.conversations import MemoryConversations
from app.repositories.leases import SQLiteDemoLeases
from app.services.calls import CallService, valid_reply
from app.services.leases import LeaseService
from app.services.office import OfficeService

REPLY = 'ආයුබෝවන්. ඔබට අවශ්‍ය සහය කුමක්ද?'


def write_wav(path: Path, frames: int = 8000, rate: int = 8000):
    with wave.open(str(path), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b'\0\0' * frames)


class FakeSpeech:
    text = 'ලීසිං ගැන විස්තර කියන්න'
    failure = False

    async def listen(self, path):
        if self.failure:
            raise ProviderError('test failure')
        return self.text


class FakeBrain:
    reply = REPLY

    def __init__(self):
        self.histories = []

    async def think(self, history, text, context):
        self.histories.append(history)
        return self.reply


class FakeAudio:
    def __init__(self, directory):
        self.directory = directory
        self.rendered = []

    def path_for(self, text):
        return self.directory / ('fallback.wav' if text == FALLBACK else 'reply.wav')

    async def render(self, text):
        self.rendered.append(text)
        path = self.path_for(text)
        write_wav(path)
        return path


class BackendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.recordings = self.root / 'recordings'
        self.recordings.mkdir()
        self.recording = self.recordings / 'call.wav'
        write_wav(self.recording)
        self.settings = Settings(_env_file=None, recording_dir=self.recordings,
                                 tts_dir=self.root, office_open='', office_close='')
        self.speech, self.brain, self.audio = FakeSpeech(), FakeBrain(), FakeAudio(self.root)
        self.history = MemoryConversations(turns=2)
        self.office = OfficeService(self.settings)
        self.calls = CallService(self.settings, self.speech, self.brain,
                                 self.history, self.audio, self.office)
        self.services = Services(self.calls, self.office, None, self.audio)

    async def test_turn_and_bounded_isolated_history(self):
        for _ in range(3):
            result = await self.calls.process_turn('one', str(self.recording))
        self.assertEqual(result.status, TurnStatus.OK)
        self.assertTrue(result.audio_path.is_file())
        self.assertEqual(len(self.history.history('one')), 4)
        await self.calls.process_turn('two', str(self.recording))
        self.assertEqual(self.brain.histories[-1], [])
        await self.calls.end_call('one')
        self.assertEqual(self.history.history('one'), [])

    async def test_empty_recording_and_transcript(self):
        write_wav(self.recording, frames=100)
        self.assertEqual((await self.calls.process_turn('one', str(self.recording))).status, TurnStatus.EMPTY)
        write_wav(self.recording)
        self.speech.text = ' '
        self.assertEqual((await self.calls.process_turn('one', str(self.recording))).status, TurnStatus.EMPTY)
        self.assertEqual(self.brain.histories, [])

    async def test_invalid_recordings(self):
        outside = self.root / 'outside.wav'
        write_wav(outside)
        with self.assertRaises(InvalidRecording):
            await self.calls.process_turn('one', str(outside))
        write_wav(self.recording, rate=24000)
        with self.assertRaises(InvalidRecording):
            await self.calls.process_turn('one', str(self.recording))
        self.recording.write_bytes(b'not a wave file')
        with self.assertRaises(InvalidRecording):
            await self.calls.process_turn('one', str(self.recording))

    async def test_failure_uses_only_existing_fallback(self):
        self.speech.failure = True
        result = await self.calls.process_turn('one', str(self.recording))
        self.assertEqual(result.status, TurnStatus.ERROR)
        self.assertIsNone(result.audio_path)
        await self.audio.render(FALLBACK)
        result = await self.calls.process_turn('one', str(self.recording))
        self.assertEqual(result.audio_path, self.audio.path_for(FALLBACK))
        self.assertEqual(self.history.history('one'), [])

    async def test_non_sinhala_output_replaced(self):
        self.brain.reply = 'Your balance is 123'
        await self.calls.process_turn('one', str(self.recording))
        self.assertEqual(self.audio.rendered, [FALLBACK])

    async def test_timeout_does_not_commit_history_or_leak_lock(self):
        async def slow(*args):
            await asyncio.sleep(1)
        self.brain.think = slow
        self.settings.turn_timeout_seconds = 0.01
        result = await self.calls.process_turn('one', str(self.recording))
        self.assertEqual(result.status, TurnStatus.ERROR)
        self.assertEqual(self.history.history('one'), [])
        self.assertEqual(self.calls._locks, {})

    async def test_same_call_turns_are_serialized(self):
        async def think(history, text, context):
            self.brain.histories.append(history)
            await asyncio.sleep(0.01)
            return REPLY
        self.brain.think = think
        await asyncio.gather(*(self.calls.process_turn('one', str(self.recording)) for _ in range(2)))
        self.assertEqual([len(history) for history in self.brain.histories], [0, 2])
        self.assertEqual(self.calls._locks, {})

    def test_manual_flows_and_phone_parity(self):
        with TestClient(create_app(self.settings, self.services)) as client:
            self.assertEqual(client.get('/test').status_code, 200)
            for text, flow in [('ආයුබෝවන්', 'greeting'), ('කාර්යාලය දැන් විවෘතද?', 'office_status'),
                               ('මගේ ලීසිං ශේෂය කීයද?', 'lease_balance'),
                               ('මට නිලධාරියෙකුට කතා කරන්න ඕනේ', 'transfer'),
                               ('සුබ දවසක්', 'goodbye')]:
                answer = client.post('/calls/text', json={'session':'one', 'text':text}).json()
                self.assertEqual(answer['flow'], flow)
                self.assertNotEqual(answer['reply'], FALLBACK)
                self.assertFalse(self.audio.rendered)
            self.assertEqual(self.brain.histories, [])
            self.assertEqual(self.history.history('one'), [])
            self.assertEqual(client.delete('/calls/text/one').status_code, 204)
            self.speech.text = 'කාර්යාලය දැන් විවෘතද?'
            answer = client.post('/calls/text', json={'session':'one', 'text':self.speech.text}).json()
            self.assertEqual(answer['source'], 'hours_unconfigured')
            client.post('/turn', data={'uuid':'one', 'file':str(self.recording)})
            self.assertEqual(self.audio.rendered, [answer['reply']])
            client.post('/calls/text', json={'session':'one','text':'ලීසිං ගන්න අවශ්‍ය ලියකියවිලි මොනවාද?'})
            self.assertEqual(len(self.brain.histories[-1]), 2)

    def test_http_legacy_and_json_contracts(self):
        with TestClient(create_app(self.settings, self.services)) as client:
            self.assertEqual(client.get('/health').json(), {'status': 'ok'})
            self.assertIsNone(client.get('/office-status').json()['is_open'])
            payload = {'uuid': 'test-call', 'file': str(self.recording)}
            response = client.post('/turn', data=payload)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers['content-type'].startswith('text/plain'))
            self.assertEqual(response.text, str(self.audio.path_for(REPLY)))
            response = client.post('/calls/turn', json=payload)
            self.assertEqual(response.json()['status'], 'ok')
            self.assertEqual(client.delete('/calls/test-call').status_code, 204)
            self.assertEqual(self.history.history('test-call'), [])
            self.assertEqual(client.post('/turn', data={'uuid': 'bad\nID', 'file': 'x'}).status_code, 422)
            self.assertEqual(client.post('/turn', data={'uuid': 'ok', 'file': str(self.root / 'outside.wav')}).status_code, 400)
            self.assertEqual(client.get('/leases/demo/DEMO-001').status_code, 404)

    def test_legacy_empty_and_failure_are_plain_text(self):
        self.speech.failure = True
        with TestClient(create_app(self.settings, self.services)) as client:
            response = client.post('/turn', data={'uuid': 'test', 'file': str(self.recording)})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.text, 'EMPTY')

    def test_office_verified_hours_boundary_holiday(self):
        self.settings.office_open = '09:00'
        self.settings.office_close = '17:00'
        local = ZoneInfo('Asia/Colombo')
        self.assertTrue(self.office.status(datetime(2026, 12, 11, 9, tzinfo=local))['is_open'])
        self.assertFalse(self.office.status(datetime(2026, 12, 11, 17, tzinfo=local))['is_open'])
        self.assertFalse(self.office.status(datetime(2026, 12, 12, 10, tzinfo=local))['is_open'])
        self.settings.office_holidays = '2026-12-11'
        self.assertFalse(self.office.status(datetime(2026, 12, 11, 10, tzinfo=local))['is_open'])

    def test_demo_lease_repository_and_endpoint(self):
        repo = SQLiteDemoLeases(self.root / 'demo.sqlite3')
        repo.initialize()
        service = LeaseService(repo)
        self.assertEqual(service.get_demo('DEMO-001').balance_minor_units, 12500000)
        self.assertIsNone(service.get_demo("DEMO-' OR 1=1 --"))
        with TestClient(create_app(self.settings, replace(self.services, leases=service))) as client:
            self.assertTrue(client.get('/leases/demo/DEMO-001').json()['demo'])
            self.assertEqual(client.get('/leases/demo/missing').status_code, 404)


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is not installed')
    async def test_real_audio_conversion_and_cache(self):
        class Speech:
            calls = 0

            async def speak(self, text):
                self.calls += 1
                stream = BytesIO()
                with wave.open(stream, 'wb') as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(24000)
                    audio.writeframes(b'\0\0' * 24000)
                return stream.getvalue()

        with TemporaryDirectory() as directory:
            speech = Speech()
            cache = AudioCache(Path(directory), 'ffmpeg', speech)
            path = await cache.render(REPLY)
            self.assertEqual(path, await cache.render(REPLY))
            self.assertEqual(speech.calls, 1)
            with wave.open(str(path), 'rb') as audio:
                self.assertEqual((audio.getframerate(), audio.getnchannels(), audio.getsampwidth()), (8000, 1, 2))

    async def test_speech_retry_and_response_validation(self):
        requests = []
        def handler(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(429, headers={'Retry-After': '0'})
            return httpx.Response(200, json={'text': 'ආයුබෝවන්'})
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'test.wav'
            write_wav(path)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                speech = SinhalaSpeechProvider(Settings(_env_file=None, sinhala_api_key='test'), client)
                self.assertEqual(await speech.listen(path), 'ආයුබෝවන්')
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].headers['authorization'], 'Bearer test')
        self.assertIn(b'sinhala-asr-1', requests[1].content)

    async def test_speech_bad_audio_and_long_retry_fail_closed(self):
        for response in [httpx.Response(200, content=b'not WAV'),
                         httpx.Response(503, headers={'Retry-After': '999'})]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
                speech = SinhalaSpeechProvider(Settings(_env_file=None, sinhala_api_key='test'), client)
                with self.assertRaises(ProviderError):
                    await speech.speak(REPLY)

    async def test_gemini_plain_reply_and_blocked_response(self):
        responses = [
            httpx.Response(200, json={'candidates': [{'finishReason': 'STOP', 'content': {
                'parts': [{'text': REPLY}]}}]}),
            httpx.Response(200, json={'promptFeedback': {'blockReason': 'SAFETY'}}),
        ]
        for index, response in enumerate(responses):
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
                brain = GeminiBrainProvider(Settings(_env_file=None, gemini_api_key='test', gemini_model='test-model'), client)
                if index == 0:
                    self.assertEqual(await brain.think([], 'hello', '{}'), REPLY)
                else:
                    with self.assertRaises(ProviderError):
                        await brain.think([], 'hello', '{}')

    def test_reply_validation_and_retry_delay(self):
        self.assertTrue(valid_reply(REPLY))
        for value in ['', 'English', 'රුපියල් 100', '你好', 'ඔව්. ඔව්. ඔව්.']:
            self.assertFalse(valid_reply(value))
        self.assertEqual(retry_delay('3'), 3)
        self.assertEqual(retry_delay('bad'), 1)
        self.assertEqual(retry_delay('Thu, 01 Jan 1970 00:00:00 GMT'), 0)


if __name__ == '__main__':
    unittest.main()

import asyncio
import copy
import os
import base64
import json
import re
import time
import traceback
from typing import Optional, Dict, Any, List
from websockets.client import WebSocketClientProtocol
from websockets.asyncio.client import connect
from discord import VoiceClient, Message
from arona.voice_engine.src.stream import QueuedStreamingPCMAudio
from arona.voice_engine.src.window import VirtualDiscordWindow, WINDOW_TOOLS, WINDOW_TOOL_NAMES, WINDOW_PROMPT
from attachment import discord_attachment_to_parts
from console import console
import config
from arona.voice_engine.src.voice_metrics import metrics as vm


def _close_code(e: BaseException):
    """WebSocket close code carried by a websockets ConnectionClosed (None for any other error)."""
    c = getattr(getattr(e, "rcvd", None), "code", None)
    return c if c is not None else getattr(e, "code", None)


_MODEL_BAD = {}   # model -> monotonic time until which LIVE_MODEL_FALLBACK is used instead
_HANDSHAKE_RETRIES = 3   # handshake timeout = network problem, retry the SAME key instead of rotating


class GeminiWebSocket:
    def __init__(self, voice: str = 'aoede', persona: str = "You are a helpful assistant") -> None:
        self.ws: Optional[WebSocketClientProtocol] = None
        self.lock: asyncio.Lock = asyncio.Lock()
        self._connecting: bool = False
        self.persona: str = persona
        self.tools = None
        self.function_handler = None
        self.current_user = None
        self.current_channel = None
        self.current_guild = None
        self._resume_handle = None      # Live session resumption handle
        self._resume_key = None         # key index that produced the handle
        self._resume_model = None       # model that issued the handle (handles are scoped to it)
        self._resume_key_val = None     # actual key that issued the handle (indices shift on rotation)
        self._key_val = None            # key used by the current connection
        self._sticky_key = None         # key whose handshake timed out; next connect() starts with it
        self._key_idx = None
        self._last_connect_resumed = False
        self._closing = False
        self._reconnect_task = None
        self._proactive_task = None
        self._tool_call_pending = False
        self._awaiting_response = False
        self._awaiting_since = 0.0
        self._last_user_audio = 0.0
        self._last_model_audio = 0.0
        self._quota_fails = 0
        self.voice_client: Optional[VoiceClient] = None
        self.receive_task: Optional[asyncio.Task] = None
        self.audio_queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue()
        self._audio_taps: set = set()   # debug web listeners: queues fed with what the bot hears
        self.audio_tx_total = 0         # cumulative audio bytes sent to Gemini (graphed in the debug TensorBoard)
        self._tx_chunks = 0             # batched "sent audio" log counters
        self._tx_bytes = 0
        self._tx_t0 = 0.0
        self._tx_last = 0.0
        self.window: VirtualDiscordWindow = VirtualDiscordWindow(self)
        self.config: Dict[str, Any] = {
            'generation_config': {
                "response_modalities": ["AUDIO"],
                'speech_config': {
                    'voice_config': {
                        'prebuilt_voice_config': {'voice_name': voice}
                 
                    }
                },
                #"enable_affective_dialog": True,
                "media_resolution": "MEDIA_RESOLUTION_HIGH"
                #"thinking_level": "LOW"
            }
        }
    
    def subscribe_audio(self) -> "asyncio.Queue[bytes]":
        """Debug tap: receive a copy of every audio chunk sent to Gemini (16 kHz mono PCM16)."""
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._audio_taps.add(q)
        return q

    def unsubscribe_audio(self, q) -> None:
        self._audio_taps.discard(q)

    def _tap_audio(self, audio_data: bytes) -> None:
        for q in list(self._audio_taps):
            try:
                q.put_nowait(audio_data)
            except asyncio.QueueFull:
                pass   # slow listener: drop instead of blocking the voice path

    @property
    def is_voice_session(self) -> bool:
        """Check if the bot is in a voice session."""
        return self.voice_client is not None and self.voice_client.is_connected()
        
    async def close(self) -> None:
        """Closes the WebSocket connection."""
        self._closing = True
        self._resume_handle = None
        self._resume_key = None
        self._resume_model = None
        self._resume_key_val = None
        task, self._proactive_task = self._proactive_task, None
        if task and task is not asyncio.current_task():
            task.cancel()
        try:
            await self.window.stop()
        except Exception as e:
            console.log(f"[Gemini Live] Failed to stop virtual window: {e}", "WARN")
        ws, self.ws = self.ws, None
        task, self.receive_task = self.receive_task, None
        if task and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                console.log(f"[Gemini Live] Receive task cleanup failed: {e}", "WARN")
        if ws:
            try:
                await ws.close()
            except Exception as e:
                console.log(f"[Gemini Live] WebSocket close failed: {e}", "WARN")

    async def connect(self) -> None:
        if self._connecting:  # a connect (ws open + setup) is already in flight
            return
        self._connecting = True
        self._closing = False
        try:
            await self._connect_inner()
        finally:
            self._connecting = False

    async def wait_ready(self) -> None:
        """Waits until an in-flight connect() (socket + setup + voice reference) has finished."""
        while self._connecting:
            await asyncio.sleep(0.05)

    def _active_model(self) -> str:
        """config.LIVE_MODEL, or LIVE_MODEL_FALLBACK while the primary was recently rejected (quota / unavailable)."""
        fb = getattr(config, "LIVE_MODEL_FALLBACK", "")
        if fb and _MODEL_BAD.get(config.LIVE_MODEL, 0) > time.monotonic():
            return fb
        return config.LIVE_MODEL

    async def _connect_inner(self) -> None:
        if self.ws and self.ws.protocol.state.name == "OPEN":
            return
        if self.ws:
            stale_ws, self.ws = self.ws, None
            try:
                await stale_ws.close()
            except Exception as e:
                console.log(f"[Gemini Live] Failed to close stale WebSocket: {e}", "WARN")

        api_key_list = os.getenv('GEMINI_API_KEY')
        try:
            api_keys = json.loads(api_key_list) if api_key_list else []
            if isinstance(api_keys, str): api_keys = [api_keys]
        except:
            api_keys = [api_key_list] if api_key_list else []
        
        base_url: str = "wss://generativelanguage.googleapis.com"
        endpoint: str = "/ws/google.ai.generativelanguage.v1alpha.GenerativeService.BidiGenerateContent"
        
        if not self.ws:
            order = list(range(len(api_keys)))
            if self._resume_handle:
                # A resumption handle is scoped to the API key AND model that issued it.
                # Suspended keys are removed from GEMINI_API_KEY (indices shift) and the
                # model can switch to LIVE_MODEL_FALLBACK, so an old handle must not be
                # reused blindly: that makes the server answer 1008 "session not found".
                _same_model = self._resume_model in (None, self._active_model())
                if _same_model and self._resume_key_val in api_keys:
                    _idx = api_keys.index(self._resume_key_val)
                    order.remove(_idx)
                    order.insert(0, _idx)
                else:
                    console.log("[Gemini Live] Resume handle is tied to an old key/model; starting a fresh session", "INFO")
                    self._resume_handle = self._resume_key = self._resume_model = self._resume_key_val = None
            if self._sticky_key in api_keys:
                _idx = api_keys.index(self._sticky_key)
                order.remove(_idx)
                order.insert(0, _idx)
            timeouts = 0
            for pos, i in enumerate(order):
                api_key = api_keys[i]
                # The handle belongs to ONE key; other keys must start fresh, otherwise
                # their setup carries a foreign handle and the server answers 1008.
                resumed = bool(self._resume_handle) and (
                    self._resume_key_val == api_key
                    or (self._resume_key_val is None and self._resume_key == i)
                )
                try:
                    uri = f"{base_url}{endpoint}?key={api_key}"
                    self.ws = await connect(
                        uri,
                        additional_headers={"Content-Type": "application/json"},
                        ping_interval=10,
                        ping_timeout=10
                    )
                    console.log(f"Connected to Gemini WebSocket (Key {i+1})", "INFO")
                    self._key_idx = i
                    self._key_val = api_key
                    self._sticky_key = None
                    await self.setup(self._resume_handle if resumed else None)
                    self.receive_task = asyncio.create_task(self.listen())
                    self._last_connect_resumed = resumed
                    if not resumed:
                        # This connection started a brand-new session: any older handle is
                        # unusable now (and may belong to another key/model).
                        self._resume_handle = self._resume_key = self._resume_model = self._resume_key_val = None
                        await self.send_voice_reference()
                    self.window.force_next()
                    self._schedule_proactive_reconnect()
                    
                    return
                except Exception as e:
                    _em = str(e).lower()
                    if resumed and any(k in _em for k in ("session not found", "session not resumable", "expired", "1008", "policy violation")):
                        # Docs: a resumption token stays valid for 2h AFTER the session
                        # terminates, so an immediate refusal is NOT real expiry. The server
                        # simply refuses to resume after abnormal drops (e.g. 1011 internal
                        # errors) and some races; the only recovery is a brand-new session.
                        console.log("[Gemini Live] Server refused session resumption (session no longer resumable); starting a fresh session", "WARN")
                        self._resume_handle = self._resume_key = self._resume_model = self._resume_key_val = None
                        order.append(i)                  # retry this key without the handle
                        continue
                    if isinstance(e, TimeoutError) and self.ws is None:
                        self._sticky_key = api_key
                        if self._closing:
                            return
                        if timeouts < _HANDSHAKE_RETRIES:
                            timeouts += 1
                            console.log(f"Gemini handshake timed out (Key {i+1}), retrying same key ({timeouts}/{_HANDSHAKE_RETRIES})", "WARN")
                            await asyncio.sleep(timeouts)
                            if self._closing:
                                return
                            order.insert(pos + 1, i)     # next iteration = same key
                            continue
                        console.log(f"Gemini handshake still timing out (Key {i+1}), giving up for now; next reconnect reuses this key", "ERROR")
                        return
                    self._sticky_key = None
                    timeouts = 0
                    console.log(f"Failed to connect to Gemini (Key {i+1}): {e}", "WARN")
                    if self._active_model() == config.LIVE_MODEL and getattr(config, "LIVE_MODEL_FALLBACK", "") \
                            and any(k in _em for k in ("quota", "not found", "not supported", "unavailable")):
                        self._quota_fails += 1
                        if self._quota_fails >= 3:       # the model itself is the problem, not one key
                            _MODEL_BAD[config.LIVE_MODEL] = time.monotonic() + 1800
                            self._quota_fails = 0
                            console.log(f"[Gemini Live] {config.LIVE_MODEL} rejected on 3 keys, using {config.LIVE_MODEL_FALLBACK} for 30 min", "WARN")
                    if resumed:
                        # Transient failure (network/timeout), NOT a refusal: keep the handle
                        # so a later reconnect can still resume this session on its own key.
                        console.log("[Gemini Live] Resume attempt failed (transient); keeping the handle for its key", "INFO")
                    self.ws = None
            console.log("All API keys failed to connect to Gemini WebSocket.", "ERROR")
            
    async def setup(self, resumption_handle: Optional[str] = None) -> None:
        tools_config = copy.deepcopy(self.tools) if self.tools else [{'google_search': {}}]
        # Virtual Discord window tools (scroll / zoom / media control)
        _decl = next((t for t in tools_config if isinstance(t, dict) and "function_declarations" in t), None)
        if _decl is not None:
            _decl["function_declarations"] = list(_decl["function_declarations"]) + WINDOW_TOOLS
        else:
            tools_config.append({"function_declarations": WINDOW_TOOLS})
        setup_msg = {
            "setup": {
                "model": f"models/{self._active_model()}", #"models/gemini-2.5-flash-native-audio-preview-12-2025", # use 3.1 now
                "generation_config": self.config["generation_config"],
                "system_instruction": {"parts": [{"text": self.persona + WINDOW_PROMPT}]},
                "tools": tools_config,
                # audio+video sessions are capped at ~2 min without compression
                "context_window_compression": {"trigger_tokens": int(getattr(config, "LIVE_COMPRESS_TRIGGER", 24000)),
                                               "sliding_window": {"target_tokens": int(getattr(config, "LIVE_COMPRESS_TARGET", 12000))}},
                "session_resumption": ({"handle": resumption_handle} if resumption_handle else {}),
                # Allow model to call multiple functions in parallel
                "tool_config": {
                    "function_calling_config": {"mode": "AUTO"}
                },
        
                ## 2. Bật Proactive (Bỏ qua tạp âm, chỉ trả lời khi cần)
                #"proactivity": {
                #    "proactive_audio": True
                #},
        
                # 3. Bật và cấu hình VAD (Tự động nhận diện giọng nói)
                "realtime_input_config": {
                    "automatic_activity_detection": {
                        "disabled": False,
                        "silence_duration_ms": 10, 
                        "start_of_speech_sensitivity": "START_SENSITIVITY_HIGH",
                        "end_of_speech_sensitivity": "END_SENSITIVITY_HIGH"
                    }
                }
            }
        }
        if self.ws:
            await self.ws.send(json.dumps(setup_msg))
            console.log("Sent setup message", "DEBUG")
            setup_response = await self.ws.recv()
            setup_result = json.loads(setup_response)
            console.log(setup_result, "DEBUG")

    async def listen(self) -> None:
        """Continuous listening loop for server messages."""
        ws = self.ws
        if not ws:
            console.log("[Gemini Live] Listener started without a WebSocket.", "ERROR")
            return
        vm.gemini_listening()
        try:
            while True:
                if ws.protocol.state.name != 'OPEN':
                    break
                try:
                    raw_response: bytes = await ws.recv()
                    vm.gemini_message()
                    response: Dict[str, Any] = json.loads(raw_response.decode("utf-8"))
                    await self.handle_message(response)
                except Exception as e:
                    vm.gemini_closed(_close_code(e))
                    console.log(
                        f"[Gemini Live] Listen loop error "
                        f"(state={ws.protocol.state.name}): {type(e).__name__}: {e}",
                        "ERROR",
                    )
                    break
        except asyncio.CancelledError:
            console.log("Listen loop cancelled", "INFO")
        finally:
            console.log(
                f"[Gemini Live] Receive loop ended "
                f"(state={ws.protocol.state.name}, still_current={self.ws is ws}); "
                "voice connection will remain active.",
                "WARN",
            )
            if self.ws is ws:
                self.ws = None
                try:
                    await ws.close()
                except Exception as e:
                    console.log(f"[Gemini Live] Failed to close ended WebSocket: {e}", "WARN")
                self._schedule_reconnect()

    async def handle_message(self, response: Dict[str, Any]) -> None:
        if "error" in response:
            console.log(f"Error in Gemini response: {response['error']}", "ERROR")
            return

        if "serverContent" in response or "toolCall" in response:
            self._awaiting_response = False
            self._last_model_audio = time.monotonic() if "serverContent" in response else self._last_model_audio

        if "sessionResumptionUpdate" in response:
            _u = response["sessionResumptionUpdate"] or {}
            if _u.get("resumable") and _u.get("newHandle"):
                self._resume_handle = _u["newHandle"]
                self._resume_key = self._key_idx
                self._resume_key_val = self._key_val
                self._resume_model = self._active_model()
        if "goAway" in response:
            console.log("[Gemini Live] goAway received, reconnecting with session resumption", "WARN")
            asyncio.create_task(self._reconnect_now())

        # Tool calls come as a top-level "toolCall" key, NOT inside serverContent
        if "toolCall" in response:
            vm.model_output()
            await self.handle_tool_use(response["toolCall"])

        if "serverContent" in response:
            server_content = response["serverContent"]

            # Interrupt: model was cut off mid-speech — clear queued audio and stop playback.
            # This lets the model stay silent, but new audio can queue normally afterwards.
            if server_content.get("interrupted"):
                console.log("[Gemini Live] Interrupted — clearing audio queue", "DEBUG")
                while not self.audio_queue.empty():
                    try:
                        self.audio_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                if self.voice_client and self.voice_client.is_playing():
                    # VoiceRecvClient.stop() also calls stop_listening(), which would deaf the bot after the first
                    # interruption. Only stop playback.
                    getattr(self.voice_client, "stop_playing", self.voice_client.stop)()

            if "modelTurn" in server_content:
                parts = server_content["modelTurn"].get("parts", [])
                for part in parts:
                    if "inlineData" in part:
                        b64data = part["inlineData"]["data"]
                        if b64data:
                            audio_bytes = base64.b64decode(b64data)
                            vm.model_output()
                            await self.play_audio(audio_bytes)

            # Flush remaining audio in voice changer buffer when turn ends
            if server_content.get("turnComplete"):
                if hasattr(self, "_voice_bridge") and self._voice_bridge and self._voice_bridge.enabled:
                    asyncio.create_task(self._voice_bridge.flush(self))

    def _schedule_reconnect(self) -> None:
        """Gemini dropped but the bot is still in the voice channel -> reconnect (resumes when we hold a handle)."""
        try:
            if self._closing or not (self.voice_client and self.voice_client.is_connected()):
                return
        except Exception:
            return
        if self._reconnect_task and not self._reconnect_task.done():
            return
        self._reconnect_task = asyncio.create_task(self._auto_reconnect())

    async def _auto_reconnect(self) -> None:
        for delay in (0.5, 1, 2, 4, 8, 15, 30, 30):
            await asyncio.sleep(delay)
            try:
                if self._closing or not (self.voice_client and self.voice_client.is_connected()):
                    return
            except Exception:
                return
            if self.ws and self.ws.protocol.state.name == "OPEN":
                return
            try:
                await self.connect()
            except Exception as e:
                console.log(f"[Gemini Live] Reconnect failed: {e}", "WARN")
            if self.ws and self.ws.protocol.state.name == "OPEN":
                console.log("[Gemini Live] Reconnected" + (" (session resumed)" if self._last_connect_resumed else " (fresh session)"), "INFO")
                return

    async def _reconnect_now(self) -> None:
        """Server announced goAway: swap the socket before it dies, keeping the session via the resumption handle."""
        if not self._resume_handle or self._connecting:
            return
        ws, task = self.ws, self.receive_task
        self.ws, self.receive_task = None, None
        if task and task is not asyncio.current_task():
            task.cancel()
        if ws:
            try:
                await ws.close()
            except Exception:
                pass
        await self.connect()
        if self.ws and self.ws.protocol.state.name == "OPEN":
            console.log(
                "[Gemini Live] goAway reconnect done "
                + ("(session resumed)" if self._last_connect_resumed else "(fresh session)"),
                "INFO",
            )

    def _schedule_proactive_reconnect(self) -> None:
        """Schedule a resume before the ~8 min hard kill (models like gemini-3.8-live never send goAway).
        LIVE_PROACTIVE_RECONNECT <= 0 disables it (models that do not hard-kill, e.g. 3.1 flash live)."""
        task = self._proactive_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        self._proactive_task = None
        if float(getattr(config, "LIVE_PROACTIVE_RECONNECT", 300)) <= 0:
            return
        self._proactive_task = asyncio.create_task(self._proactive_loop())

    def _proactive_busy(self) -> bool:
        now = time.monotonic()
        quiet = float(getattr(config, "LIVE_PROACTIVE_IDLE_QUIET", 1.5))
        cap = float(getattr(config, "LIVE_PROACTIVE_AWAIT_CAP", 30.0))
        if self._tool_call_pending:
            return True
        if self._awaiting_response and now - self._awaiting_since < cap:
            return True
        if now - self._last_user_audio < quiet:
            return True
        if now - self._last_model_audio < quiet:
            return True
        if not self.audio_queue.empty():
            return True
        try:
            if self.voice_client and self.voice_client.is_playing():
                return True
        except Exception:
            pass
        return False

    async def _proactive_loop(self) -> None:
        delay = float(getattr(config, "LIVE_PROACTIVE_RECONNECT", 300))
        if delay <= 0:      # disabled (models without the ~8 min hard kill)
            return
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        if self._closing or not self.ws or self.ws.protocol.state.name != "OPEN":
            return
        if not self._resume_handle:
            console.log("[Gemini Live] Proactive reconnect skipped: no resumption handle", "WARN")
            return
        _wait_logged = False
        # Do tre toi da cho call ranh: call ban keo dai (mic/musik lien tuc) khong duoc de starve
        # muc dich chinh — reconnect truoc moc ~8 phut, neu khong server tu ngat (1008) va mat session.
        deadline = time.monotonic() + float(getattr(config, "LIVE_PROACTIVE_MAX_WAIT", 60.0))
        while not self._closing and self.ws and self.ws.protocol.state.name == "OPEN":
            if not self._proactive_busy():
                break
            if time.monotonic() >= deadline:
                console.log(
                    f"[Gemini Live] Call busy for {getattr(config, 'LIVE_PROACTIVE_MAX_WAIT', 60.0):.0f}s; "
                    "forcing proactive reconnect before the hard kill", "WARN")
                break
            if not _wait_logged:
                console.log("[Gemini Live] Proactive reconnect due but call is busy; waiting for idle", "INFO")
                _wait_logged = True
            try:
                await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                return
        if self._closing or not self.ws or self.ws.protocol.state.name != "OPEN":
            return
        console.log(f"[Gemini Live] Proactive reconnect after {delay:.0f}s to avoid the ~8 min hard kill", "WARN")
        self._proactive_task = None
        await self._reconnect_now()
        if not self.ws or self.ws.protocol.state.name != "OPEN":
            self._schedule_reconnect()

    async def play_audio(self, audio_data: bytes) -> None:
        if not self.voice_client or not self.voice_client.is_connected():
            return
        
        self._last_model_audio = time.monotonic()
        await self.audio_queue.put(audio_data)
        
        if not self.voice_client.is_playing():
             source = QueuedStreamingPCMAudio(self.audio_queue)
             self.voice_client.play(source, after=lambda e: console.log(f"Playback finished: {e}", "DEBUG") if e else None)
        
    def _flush_tx_log(self) -> None:
        if self._tx_chunks:
            console.log(
                f"[Gemini] Sent {self._tx_chunks} audio chunks ({self._tx_bytes} bytes, "
                f"{self._tx_last - self._tx_t0:.1f}s)", "DEBUG")
        self._tx_chunks = self._tx_bytes = 0

    async def send_audio_chunk(self, audio_data: bytes) -> None:
        if not self.ws or not self.ws.protocol.state.name == 'OPEN':
            # Every 20ms chunk used to log + call connect() while the socket was down (hundreds of
            # WARN lines/s). Drop chunks while a reconnect is in flight and retry at most every 2s.
            if self._connecting:
                return
            _rt = time.monotonic()
            if _rt - getattr(self, "_last_audio_reconnect", 0.0) < 2.0:
                return
            self._last_audio_reconnect = _rt
            console.log("[Gemini] Connection lost/closed. Reconnecting for audio...", "WARN")
            await self.connect()
            
        if not self.ws or self.ws.protocol.state.name != 'OPEN':
            return

        # batched log: one line per speech burst (or every 5 s of continuous speech), not one per packet
        _now = time.monotonic()
        if self._tx_chunks and _now - self._tx_last > 1.0:
            self._flush_tx_log()
        if not self._tx_chunks:
            self._tx_t0 = _now
        self._tx_chunks += 1
        self._tx_bytes += len(audio_data)
        self.audio_tx_total += len(audio_data)
        vm.user_chunk()
        self._tx_last = _now
        if _now - self._tx_t0 >= 5.0:
            self._flush_tx_log() 
        self._tap_audio(audio_data)
        self._last_user_audio = _now
        self._awaiting_response = True
        self._awaiting_since = _now
        msg = {
            "realtime_input": {
                "audio": {
                    "mime_type": "audio/pcm;rate=16000",
                    "data": base64.b64encode(audio_data).decode("utf-8")
                }
            }
        }
        try:
            await self.ws.send(json.dumps(msg))
        except Exception as e:
            console.log(f"[Gemini] Send audio error: {e}", "ERROR")

    @staticmethod
    def _load_ref_audio_pcm16(path: str) -> tuple[bytes, int]:
        """Reads a WAV file and returns (raw mono 16-bit PCM bytes, sample_rate).
        Only converts bit-depth/channel count if needed — the Live API resamples
        on its own as long as the real sample rate is declared in the mime type
        (e.g. "audio/pcm;rate=<actual_rate>"), so no manual resampling here."""
        import wave
        with wave.open(path, "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())

        try:
            import audioop
            if sampwidth != 2:
                frames = audioop.lin2lin(frames, sampwidth, 2)
                sampwidth = 2
            if n_channels != 1:
                frames = audioop.tomono(frames, sampwidth, 0.5, 0.5)
        except ImportError:
            console.log("[Gemini Live] audioop unavailable, sending reference audio as-is (mono/16-bit not verified)", "WARN")

        # The 2.5 native-audio model rejects a sample-rate change after the first audio input
        # (1007 "Sample rate changed from previously 32000 to 16000"), and the mic stream is 16 kHz,
        # so the reference clip has to be 16 kHz as well.
        if framerate != 16000:
            try:
                import audioop
                frames, _ = audioop.ratecv(frames, 2, 1, framerate, 16000, None)
                framerate = 16000
            except ImportError:
                console.log("[Gemini Live] audioop unavailable, cannot resample reference audio to 16 kHz", "WARN")

        return frames, framerate

    async def send_voice_reference(self) -> None:
        """Primes the session with a short reference clip so Gemini mimics its
        tone/rhythm for the rest of the voice call.

        NOTE: the Live API only accepts raw 16-bit PCM audio (mono, little-endian)
        — no WAV/MP3/etc. containers, and not as inline_data in client_content
        turns either (that closes the socket with 1008 "Operation is not
        implemented"). Audio must go through realtime_input, so it's bracketed
        with explicit BEGIN/END REF AUDIO marker turns via client_content: an
        opening marker (turn left open, so it doesn't trigger a response), then
        the clip itself, then a closing marker with the transcript that
        explicitly tells the model this was calibration data, not a request
        from Sensei — otherwise the model's ASR/VAD will transcribe and act on
        the clip's spoken content like real user speech (confirmed: it fired a
        schaledb_query for "Shiroko" straight from the ref clip's transcript).
        The real sample rate is declared in the mime type so the API resamples
        it server-side — no local resampling needed.
        """
        if not self.ws:
            return

        try:
            pcm_data, sample_rate = self._load_ref_audio_pcm16(config.VOICE_CALL_REF_AUD)
        except Exception as e:
            console.log(f"[Gemini Live] Failed to load voice reference audio: {e}", "ERROR")
            return

        begin_marker = (
            "=== BEGIN REF AUDIO ===\n"
            "これから送る音声はトーン調整用のリファレンスです。システムのデータで先生の発言ではないので、応答しないでください。"
        )
        end_marker = (
            "=== END REF AUDIO ===\n"
            f"トランスクリプト（参考）: 「{config.VOICE_CALL_REF_TEXT}」\n\n"
            "転写・翻訳・応答・実行はせず、トーンと話すリズムだけを静かに取り入れてください。"
            "今すぐ、クリップには触れず、短くキャラクターらしい挨拶だけを返し、先生の最初のメッセージを待ってください。"
        )

        try:
            await self.ws.send(json.dumps({
                "client_content": {
                    "turns": [{"role": "user", "parts": [{"text": begin_marker}]}],
                    "turn_complete": False
                }
            }))
        except Exception as e:
            console.log(f"[Gemini Live] Failed to send BEGIN REF AUDIO marker: {e}", "ERROR")
            return

        mime_type = f"audio/pcm;rate={sample_rate}"
        try:
            await self.ws.send(json.dumps({
                "realtime_input": {
                    "audio": {
                        "mime_type": mime_type,
                        "data": base64.b64encode(pcm_data).decode("utf-8")
                    }
                }
            }))
        except Exception as e:
            console.log(f"[Gemini Live] Failed to send voice reference audio: {e}", "ERROR")
            return

        try:
            await self.ws.send(json.dumps({
                "client_content": {
                    "turns": [{"role": "user", "parts": [{"text": end_marker}]}],
                    "turn_complete": True
                }
            }))
            console.log(f"[Gemini Live] Sent bracketed voice reference audio ({mime_type})", "INFO")
        except Exception as e:
            console.log(f"[Gemini Live] Failed to send END REF AUDIO marker: {e}", "ERROR")

    async def send_video_frame(self, jpeg: bytes) -> None:
        """Streams one JPEG frame (the virtual Discord window) through realtime video input."""
        if not self.ws or not self.ws.protocol.state.name == 'OPEN':
            return
        try:
            await self.ws.send(json.dumps({
                "realtime_input": {"video": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode("utf-8")}}
            }))
        except Exception as e:
            console.log(f"[Gemini] Send video frame error: {e}", "ERROR")

    async def send_realtime_text(self, text: str) -> None:
        """Sends text mid-session through realtime input (the model reacts to it like live input)."""
        if not self.ws or not self.ws.protocol.state.name == 'OPEN':
            return
        try:
            if re.search(r"3\.\d", self._active_model()):
                # 3.1 live: client_content is only for seeding history, mid-session text goes through realtime input
                msg = {"realtime_input": {"text": text}}
            else:
                # 2.5 native audio: regular user turn
                msg = {"client_content": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turn_complete": True}}
            await self.ws.send(json.dumps(msg))
            self._awaiting_response = True
            self._awaiting_since = time.monotonic()
        except Exception as e:
            console.log(f"[Gemini] Send realtime text error: {e}", "ERROR")

    async def send_message(self, text: str) -> None:
        """Sends a text message (context or system info) without blocking for audio response immediately."""
        if not self.ws: return
        msg = {
            "client_content": {
                "turns": [{"role": "user", "parts": [{"text": text}]}],
                "turn_complete": True
            }
        }
        await self.ws.send(json.dumps(msg))

    async def send_multimodal_message(self, text: str, images: List[Dict[str, Any]] = None) -> None:
        """Sends a multimodal message (text + images) to the model."""
        if not self.ws or not self.ws.protocol.state.name == 'OPEN':
            console.log("Live agent websocket closed, restarting...", "WARN")
            await self.connect()

        if not self.ws: return
        parts = [{"text": text}]
        if images:
            for img in images:
                parts.append({
                    "inline_data": {
                        "mime_type": img.get("mime_type"),
                        "data": img.get("data")
                    }
                })
        msg = {
            "client_content": {
                "turns": [{"role": "user", "parts": parts}],
                "turn_complete": True
            }
        }
        await self.ws.send(json.dumps(msg))
        self._awaiting_response = True
        self._awaiting_since = time.monotonic()

    async def handle_tool_use(self, tool_use: Dict[str, Any]) -> None:
        self._tool_call_pending = True
        try:
            await self._handle_tool_use_inner(tool_use)
        finally:
            self._tool_call_pending = False

    async def _handle_tool_use_inner(self, tool_use: Dict[str, Any]) -> None:
        func_calls = tool_use.get("functionCalls", [])
        function_responses = []

        for call in func_calls:
            name = call["name"]
            args = call["args"]
            call_id = call["id"]
            console.log(f"[Gemini Live] Tool Call: {name} {args}", "INFO")
            
            result = "Function execution failed or handler not set."
            if name in WINDOW_TOOL_NAMES:
                result = await self.window.handle_tool(name, args)
            elif self.function_handler:
                # Mock message object
                class MockMsg: pass
                mock_msg = MockMsg()
                mock_msg.author = self.current_user
                mock_msg.channel = self.current_channel
                mock_msg.guild = self.current_guild
                mock_msg.id = f"live{time.time_ns()}"   # tools key per-call state by message.id
                mock_msg.from_live = True   # tool call made by the Live model itself (see leave_voice_channel)
                
                try:
                    result = await self.function_handler(name, args, mock_msg)
                except Exception as e:
                    console.log(f"Tool execution error: {e}", "ERROR")
                    result = f"Error: {e}"
            
            function_responses.append({
                "name": name,
                "id": call_id,
                "response": {"result": result}
            })

        if function_responses:
            msg = {
                "tool_response": {
                    "function_responses": function_responses
                }
            }
            if self.ws:
                await self.ws.send(json.dumps(msg))
            self._awaiting_response = True
            self._awaiting_since = time.monotonic()
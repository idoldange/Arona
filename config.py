# ============================================================
# config.py
# ============================================================


# ── Discord ──────────────────────────────────────────────────

ADMINS           = [1048484561966866462]     # User IDs with admin access
IGNORE           = []                        # Ignore messages mentioning these role IDs
INFLIGHT_DELAY   = 10.0                      # seconds to consider a follow-up message as part of the same request

# Channel that gets the bot's start / online / offline notices (0 = disabled).
# If it is an announcement (news) channel the notice is also published (crossposted).
STATUS_CHANNEL_ID = 1587524800728014889
STATUS_PUBLISH = True


# ── Gemini API ───────────────────────────────────────────────

DEFAULT_MODEL       = "gemini-3.5-flash-lite"
FALLBACK_MODEL      = "gemini-3.6-flash"          # 503
RATE_LIMIT_MODEL    = "gemini-3.5-flash-lite"     # 429
RATE_LIMIT_MODEL_   = "gemini-4-hydrogen"         # 429 on RATE_LIMIT_MODEL

#BYOK
BYOK_DEFAULT_MODEL       = "gemini-3.6-flash"
BYOK_FALLBACK_MODEL      = "gemini-3.5-flash-lite"# 503
BYOK_RATE_LIMIT_MODEL    = "gemini-3.5-flash-lite"# 429
BYOK_RATE_LIMIT_MODEL_   = "gemini-4-hydrogen"    # 429 on RATE_LIMIT_MODEL

LITE_MODEL          = "gemini-3.5-flash-lite"
LIVE_MODEL          = "gemini-3.1-flash-live-preview"
DEFAULT_TEMPERATURE = 1.0
MAX_RETRIES         = 1                      # rounds
# Hard cap on the number of HTTP requests a single ask_gemini() call may send to the
# Gemini API, counted across every key and every round. Distinct from MAX_RETRIES,
# which only counts rounds — with N keys in the pool one round alone fans out into up
# to N requests. -1 (default) = unlimited, so the normal chat path keeps its full
# key-rotation behaviour; only callers that want a tighter budget pass max_attempts.
MAX_ATTEMPTS        = -1                     # total API requests per ask_gemini call, -1 = unlimited
# Request budget for the background personalization pass (utils/impression.py). Kept
# separate from MAX_ATTEMPTS so the impression update can be given a tighter or looser
# cap than a normal reply without touching the main chat path.
IMPRESSION_MAX_ATTEMPTS = 3                  # API requests allowed per impression update
DEFAULT_TIMEOUT     = 600                    # seconds
ENABLE_FUNCTIONS    = True

# Reference audio for voice call for gemini to mimic the "vibe"
VOICE_CALL_REF_AUD  = "./arona/voice_engine/ref/tts.wav"  
# Transcript of the reference audio for gemini to mimic the "vibe"
DEBUG_WEB_HOST = "0.0.0.0"  # debug mode only: web panel at /debug (call UI, system stats, bash terminal, python console). Needs a login (user idoldange + pass.txt password, same as server.js). 0.0.0.0 = reachable from the whole network, and the terminal/python pages run code on this PC, so use 127.0.0.1 unless you really need remote access (and then put HTTPS in front: the cookie is only marked Secure over https).
DEBUG_WEB_PORT = 47813
VIDEO_RX = True  # EXPERIMENTAL: receive members' camera / screen share into the voice-call window (needs restart; patches discord.py's voice handshake)
VOICE_CALL_REF_TEXT = "せんせい、おつかれさまです！シロコせんぱいたちからのほうこくをまとめましたよ。えへへ、きょうもいちにち、いっしょにがんばりましょうね！じゅんびはいいですか、せんせい？"

# Quotas and limits for free-tier users
FREE_TIER_DAILY_LIMIT   = 30                 # messages/day per user without own key(just use your own free key bro)
GLOBAL_DAILY_SOFT_LIMIT = 0                  # total messages/day across all free-tier users, 0 = disabled

# Retry DEFAULT_MODEL this many times on 503 before falling back to FALLBACK_MODEL
# (instead of switching models on the very first 503)
DEFAULT_MODEL_503_RETRIES = 3                # 503s on DEFAULT_MODEL before switching to FALLBACK_MODEL

# Send decoy requests to break 503 loops
UNSTICK_ON_503        = True                 # enable/disable the whole mechanism
UNSTICK_503_THRESHOLD = 6                    # consecutive 503s (across rounds/keys) before firing

# Give up and report an error after this many consecutive 503s (across rounds/keys),
# regardless of the unstick decoy mechanism. 0 disables the abort.
MAX_CONSECUTIVE_503_ROUNDS = 6
UNSTICK_MODEL       = FALLBACK_MODEL         # decoy uses the main model to improve chances of recovery

MAX_FUNCTION_TURNS  = 100
THINKING_MSG_DELAY  = 20                     # seconds before sending "thinking deeper" message
INCLUDE_THOUGHT     = False

SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT",         "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH",        "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",  "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT",  "threshold": "BLOCK_NONE"},
]


# ── Logging Config ───────────────────────────────────────────

LOG_DIR = ".\\logs"
LOG_PER_FILE = 100 
MAX_LOG_FILES = 10


# ── Cache ────────────────────────────────────────────────────

# Web crawl
CACHE_MAX_SIZE = 100
CACHE_TTL      = 3600          # 1 hour in seconds

# Thought signatures
THOUGHT_SIG_EXPIRE_HOURS = 720 # 30 days

# Gif fetching
GIF_CACHE_TTL_SECONDS = 36000  # 10 hours
GIF_CACHE_MAX_ITEMS = 100

# ── Reverse Image Search ─────────────────────────────────────

SEARCH_URL = "https://serpapi.com/search.json"


# ── Scheduler ────────────────────────────────────────────────

MAX_SCHEULED_TASK_RETRIES = 5  # Max retries for a failed scheduled task before giving up


# ── Chess Engine (local, no Gemini calls) ────────────────────

# Override with env var CHESS_ENGINE_PATH if set. Otherwise auto-detected at
# runtime from games/assets/engine/ or system PATH (any UCI-compatible engine
# works — Stockfish, Lc0, etc).
CHESS_ENGINE_PATH        = None
CHESS_ENGINE_DEFAULT_ELO = 1500
CHESS_ENGINE_MIN_ELO     = 400
CHESS_ENGINE_MAX_ELO     = 3200  # anything above 3190 = full power, one slider notch
# Full power (top of the slider)
CHESS_FULL_POWER_TIME     = 6.0   # max seconds per move
CHESS_MITTENS_TIME        = 12.0  # max seconds per move for Mittens (Elo 1): double full power
CHESS_FULL_POWER_SHOWN_ELO = 3800 # displayed strength: estimate on the CCRL Blitz scale, not measured
CHESS_FULL_POWER_DYNAMIC  = True  # Stockfish decides: easy moves fast, hard ones up to the time above
CHESS_FULL_POWER_THREADS  = 12    # CPU threads for Stockfish at full power
CHESS_FULL_POWER_HASH_MB  = 1024  # Stockfish memory at full power
CHESS_PONDER              = True  # full power only: think during the player's turn (faster replies, uses CPU)
CHESS_PONDER_MAX_SECONDS  = 120   # stop pondering and free the engine after this long without a move
CHESS_ENGINE_MOVE_TIME   = 0.5   # seconds to let the user see their move before Arona starts thinking
CHESS_ENGINE_THINK_TIME  = 60.0  # safety ceiling (seconds) per engine search; actual time scales with position complexity


# ── Docker ───────────────────────────────────────────────────

DOCKER_DESKTOP_PATH = "C:\\Program Files\\Docker\\Docker\\Docker Desktop.exe"


# ── Affection System ─────────────────────────────────────────

# Tick timing
TICK_INTERVAL     = 10.0       # seconds per tick
DB_FLUSH_EVERY_N  = 6          # flush to DB every N ticks (~60s)
TEMP_READ_EVERY_N = 5          # read CPU temp every N ticks

# Idle / sleep thresholds (seconds)
DROWSY_AFTER         = 1000.0  # no longer penalises, kept for reference
SLEEP_AFTER          = 3600.0  # 1h idle → Arona considered sleeping
WAKE_DISPLAY_WINDOW  = 30      # seconds to show "just woke" state
SLEEP_REGEN_PER_TICK = 1.0
HAPPY_CAP            = 40.0    # mood cap while sleeping/regenerating

# "Shocked" overlay state duration
SHOCKED_DURATION_SECONDS = 60.0

# Mood drift & decay
DRIFT_STD      = 0.75
DECAY_PER_TICK = 0.25

# CPU temperature thresholds → mood delta per tick
TEMP_FREEZE = 38.0
TEMP_FREEZE_DELTA = -0.6       # too cold
TEMP_COOL   = 42.0    
TEMP_COOL_DELTA   =  0.0       # slightly cool, neutral
TEMP_SWEET  = 52.0    
TEMP_SWEET_DELTA  =  0.3       # comfortable range
TEMP_WARM   = 68.0    
TEMP_WARM_DELTA   = -0.5       # warm, slightly uncomfortable
TEMP_HOT    = 78.0    
TEMP_HOT_DELTA    = -1.0       # hot
TEMP_OVER   = 87.0    
TEMP_OVER_DELTA   = -3.0       # overheating, at this point we should probably clean up the fans or something

# Mood levels: (min, max, label, description)
MOOD_LEVELS = [
    (-100, -60, "angered",   "Arona is genuinely angry. She's curt, cold, and does not hide her frustration."),
    ( -60, -20, "sad",       "Arona is sad and a little withdrawn. She still helps, but her energy is low."),
    ( -20,  15, "default",   "Arona is in her usual composed, professional state."),
    (  15,  50, "happy",     "Arona is happy — warm, expressive, and enjoying the conversation."),
    (  50,  80, "motivated", "Arona is energized and eager. She's proactive, enthusiastic, and on the ball."),
    (  80, 101, "delighted", "Arona is absolutely delighted. Bubbly, playful, and very engaged."),
]

# Bond ranks: (min_bond, max_bond, rank_name, exp_multiplier)
RANKS = [
    (  0,  10, "0-10"  , 1.00),  # Not in the system yet
    ( 10,  25, "10-25" , 0.75),  # Channel just opened
    ( 25,  45, "25-45" , 0.55),  # Recognized, trusted enough
    ( 45,  60, "45-60" , 0.38),  # The title means something now
    ( 60,  75, "60-75" , 0.25),  # Sharing the mission
    ( 75,  90, "75-90" , 0.14),  # Deep in the inner world
    ( 90, 100, "90-100", 0.07),  # Arona's own, not just a user
    (100, 101, "Max"   , 0.00),  # Cap — Arona's entire world
]

BASE_EXP_MIN = 0.4
BASE_EXP_MAX = 4.4

# Bond decay (idle): each whole day beyond the grace period costs BOND_DECAY_PER_DAY,
# never dropping below the lower bound of the user's current rank.
BOND_DECAY_GRACE_DAYS = 30.0
BOND_DECAY_PER_DAY    = 0.1
BOND_DECAY_CHECK_SECS = 3600.0

# Model-driven bond change via <bond>N</bond> (clamped, per-user cooldown)
BOND_TAG_MIN      = -8.0
BOND_TAG_MAX      =  5.0

# Special relationship (saved-info key `relationship`, see affection/special.py)
SPECIAL_MIN_BOND      = 25.0   # bond needed before the model may set it
SPECIAL_STRAINED_BOND = 15.0   # below this it is shown as strained and loses its effects
SPECIAL_LABEL_MAX     = 30
SPECIAL_DESC_MAX      = 80
SPECIAL_DECAY_MULT    = 0.5    # bond idle decay x this
SPECIAL_LEAK_MULT     = 1.5    # share of the user's mood leaking into the global mood x this
SPECIAL_WARMTH_BONUS  = 0.05   # extra warmth toward this user
BOND_TAG_COOLDOWN = 300.0   # seconds between applied NEGATIVE tags per user (positive tags have no cooldown)
BOND_TAG_DAILY_CAP = 15.0   # max total bond gained per user per day through positive <bond> tags (day in TIMEZONE)

# ── Emotion vector (affection/mood.py) ───────────────────────
TIMEZONE = "Asia/Ho_Chi_Minh"   # used for the daily bond cap and night-time fatigue

EMOTIONS = ("joy", "warmth", "excitement", "sadness", "anger", "anxiety", "surprise", "fatigue", "curiosity")
POSITIVE_EMOS = ("joy", "warmth", "excitement", "curiosity")
NEGATIVE_EMOS = ("sadness", "anger", "anxiety")

# Resting level of each emotion (0..1). valence() is measured relative to this, so baseline == valence 0.
EMO_BASELINE = {
    "joy": 0.25, "warmth": 0.30, "excitement": 0.10, "sadness": 0.05, "anger": 0.02,
    "anxiety": 0.05, "surprise": 0.0, "fatigue": 0.05, "curiosity": 0.20,
}
# Half-life (seconds) of the pull back to baseline for the GLOBAL vector.
EMO_HALFLIFE = {
    "joy": 40 * 60, "warmth": 90 * 60, "excitement": 20 * 60, "sadness": 120 * 60, "anger": 60 * 60,
    "anxiety": 45 * 60, "surprise": 60, "fatigue": 180 * 60, "curiosity": 30 * 60,
}
# Contribution of each emotion to the legacy single-number mood (valence). surprise is arousal, not valence.
VALENCE_WEIGHTS = {
    "joy": 1.0, "warmth": 0.7, "excitement": 0.5, "curiosity": 0.2,
    "sadness": -1.0, "anger": -1.0, "anxiety": -0.5, "fatigue": -0.2, "surprise": 0.0,
}

# Interference: (source, target, coefficient per 10s tick x source salience). Salience = level - baseline (>= 0).
# Anything not listed is 0 — do not add rules implicitly.
EMO_INTERACTIONS = [
    ("anger", "joy", -0.004), ("anger", "warmth", -0.002), ("anger", "curiosity", -0.002),
    ("warmth", "anger", -0.003),
    ("joy", "sadness", -0.003), ("joy", "anxiety", -0.001), ("joy", "curiosity", +0.001),
    ("sadness", "joy", -0.0015), ("sadness", "anxiety", +0.002),
    ("anxiety", "curiosity", -0.002),
    ("excitement", "curiosity", +0.001),
    ("fatigue", "excitement", -0.003), ("fatigue", "curiosity", -0.002), ("fatigue", "joy", -0.0015),
]

# CPU temperature (existing TEMP_*_DELTA values, in old mood units) -> emotion pressure per tick.
TEMP_ANXIETY_COEF = 0.0005   # x |negative delta|
TEMP_ANGER_COEF   = 0.0004   # x |negative delta|
TEMP_WARMTH_COEF  = 0.0004   # x positive delta

# Tags: <mood>joy+8 anxiety+3 | reason</mood>   (1 unit = 0.01 intensity)
EMO_UNIT = 0.01
EMO_TAG_MAX = 15            # per emotion, in units
EMO_TAG_MAX_COUNT = 3       # emotions per tag
LEGACY_TAG_SCALE = 0.15 / 30.0   # legacy <mood>N</mood> (N in -30..30) -> intensity (N=30 -> 0.15)
TAG_DEDUPE_WINDOW = 120.0   # seconds; same (turn, tag) applied once

# Offline (sleeping / user silent) decay: multiplies the half-life, so < 1 means "fades faster".
OFFLINE_DECAY_MULT = {"anger": 0.4, "anxiety": 0.4, "sadness": 0.7}

# Per-user emotion offset layer
USER_OFFSET_MAX = 0.6
USER_HALFLIFE = {
    "joy": 90 * 60, "warmth": 180 * 60, "excitement": 60 * 60, "sadness": 150 * 60, "anger": 120 * 60,
    "anxiety": 90 * 60, "surprise": 120, "curiosity": 60 * 60,
}
USER_IDLE_PURGE = 24 * 3600.0
LEAK_POSITIVE = 0.25         # share of a user's positive delta that also reaches the global vector
LEAK_NEGATIVE = 0.10         # same for negative emotions (anger/sadness/anxiety)
LEAK_HOURLY_CAP = 0.10       # max total leak per emotion per hour into the global vector
# Bond coupling (mood is temporary, bond is durable)
BOND_FORGIVE_DIV = 250.0     # negative-emotion deltas are scaled by 1 - min(BOND_FORGIVE_MAX, bond / BOND_FORGIVE_DIV)
BOND_FORGIVE_MAX = 0.4
BOND_WARMTH_PER_POINT = 0.002  # personal warmth bonus = min(BOND_WARMTH_MAX, bond * this)
BOND_WARMTH_MAX = 0.2
WARMTH_FLOOR_PER_BOND = 0.001  # personal warmth offset never decays below bond * this

# Collapse (which emotions are "shown"), with override on big swings
COLLAPSE_MIN = 30.0
COLLAPSE_MAX = 60.0
COLLAPSE_TEMP = 0.15
COLLAPSE_SECOND_MIN = 0.12            # a 2nd emotion is shown only if its salience >= this ...
COLLAPSE_SECOND_RATIO = 0.5           # ... and >= this fraction of the first
COLLAPSE_OVERRIDE_DELTA = 0.12        # cumulative gain since the last collapse that forces a re-collapse
COLLAPSE_OVERRIDE_SURPRISE = 0.4      # surprise at/above this always re-collapses
COLLAPSE_OVERRIDE_MARGIN = 0.2        # a new top emotion beating the shown one by this re-collapses
COLLAPSE_OVERRIDE_MIN_GAP = 10.0      # seconds between two overrides

# Cause journal (why does Arona feel this way)
CAUSE_REASON_MAX = 60
CAUSE_MIN_DELTA = 0.03       # smaller deltas are not logged as causes
CAUSE_SHOW_MIN = 0.05        # a cause is shown while its decayed contribution is >= this
CAUSE_PRUNE_MIN = 0.01       # ... and deleted below this
CAUSE_MAX_AGE = 48 * 3600.0
CAUSE_MAX_PER_EMO = 3        # per (user, emotion)
CAUSE_TOTAL_MAX = 200
CAUSE_SHOW_PER_EMO = 3       # max 'Why' causes shown to the model per displayed emotion
CAUSE_SHOW_MAX = 5           # max 'Why' causes shown to the model in total
RECENT_CHANGES_SHOW = 5      # max recent mood changes (delta + reason) shown to the model; 0 = off
RECENT_CHANGES_WINDOW = 3 * 3600.0   # only changes newer than this (seconds) are shown
CHANGE_STRONG = 0.10         # |applied delta| >= this -> "strong"
CHANGE_MEDIUM = 0.05         # >= this -> "medium", below -> "slight"

# Fatigue (backend-driven): relaxes toward a target made of base + night + recent activity
FATIGUE_RISE_HALFLIFE = 45 * 60
FATIGUE_SLEEP_HALFLIFE = 30 * 60
FATIGUE_ACTIVITY_WINDOW = 1800.0
FATIGUE_ACTIVITY_FULL = 60       # messages in the window that give the full activity bonus
FATIGUE_ACTIVITY_MAX = 0.30
FATIGUE_NIGHT_BONUS = 0.30       # local 23:00-06:00
FATIGUE_LATE_BONUS = 0.10        # local 22:00-23:00 and 06:00-07:00
FATIGUE_WAKE_BUMP = 0.15
SLEEP_JOY_REGEN_PER_TICK = 0.001 # while asleep, joy regenerates up to SLEEP_JOY_CAP
SLEEP_JOY_CAP = 0.45

# Label readout (dominant emotion -> halo/label). Below its threshold an emotion maps to "default".
LABEL_THRESHOLDS = {"surprise": 0.30, "anger": 0.12, "sadness": 0.12, "excitement": 0.15, "joy": 0.12, "warmth": 0.10}  # level ABOVE baseline
LABEL_DELIGHTED_JOY = 0.65     # absolute joy level
EMO_DRIFT_STD = 0.002        # per-tick random drift on joy/curiosity/anxiety (keeps her from being static)
MOOD_LABEL_DESC = {lbl: desc for _lo, _hi, lbl, desc in MOOD_LEVELS}
MOOD_LABEL_DESC["shocked"] = "Arona is genuinely shocked, caught completely off guard."

# Per-user relationship axes (affection/relation.py). Rest = 0.5 (tension rests at 0). Half-lives are in seconds.
REL_ENABLED = True
REL_UNIT = 0.01              # <rel>trust+3</rel> = 0.03
REL_TAG_MAX = 15             # max units per axis per tag
REL_TAG_MAX_COUNT = 3        # axes per tag
REL_HALFLIFE = {"trust": 60 * 86400.0, "respect": 60 * 86400.0, "tension": 3 * 86400.0,
                "playfulness": 14 * 86400.0, "ease": 14 * 86400.0, "openness": 30 * 86400.0}
REL_EVENTS_KEEP = 6          # recent changes remembered per user (RAM)
REL_EVENTS_WINDOW = 6 * 3600.0   # only changes newer than this are shown to the model
REL_SHOW_DEV = 0.12          # an axis is shown in the prompt only when |level - rest| >= this
REL_TENSION_HL_MULT = 1.5    # negative-feeling half-life x (1 + this * tension)
REL_TRUST_FORGIVE = 0.4      # ... x (1 - this * (trust - 0.5))
REL_TENSION_EXP_CUT = 0.5    # bond gain per message x (1 - this * tension)
REL_SPECIAL_MIN_TRUST = 0.5  # special relationship needs trust >= this and tension <= next
REL_SPECIAL_MAX_TENSION = 0.3


# ── Database ─────────────────────────────────────────────────

import os
_BASE              = os.path.dirname(os.path.abspath(__file__))
DB_DIR             = os.path.join(_BASE,  "database")
SAVEDINFO_DB_PATH  = os.path.join(DB_DIR, "saved_information.db")  # User's saved info and impressions
VECTOR_DB_PATH     = os.path.join(DB_DIR, "vector_db")             # Persistent storage for ChromaDB to optimize SQLite performance
AFFECTION_DB_PATH  = os.path.join(DB_DIR, "affection.db")          # Mood and bond data
BYOK_DB_PATH       = os.path.join(DB_DIR, "apikeys.db")            # User's own API keys and usage data
PRESENCES_DB_PATH  = os.path.join(DB_DIR, "presences_tracker.db")  # Discord presence tracker records/history
TIMELINE_DB_PATH   = os.path.join(DB_DIR, "timeline.db")          # Memory Lane: per-user relationship moments


# ── Vector Database ──────────────────────────────────────────

EMBEDDING_MODEL = "BAAI/bge-m3"                                    # BGE-M3 model for embeddings
INFERENCE_DEVICE = "cpu"                                           # Device for model inference (CPU/GPU)


# ── Voice Changer ────────────────────────────────────────────

# Generation config
RVC_ENABLED        = True
RVC_MODEL_PATH     = "rvc/models/pretraineds/custom/arona.pth"          
RVC_F0_UP_KEY      = 5         # int
RVC_POST_PROCESS   = False
RVC_PITCH_SHIFT    = 0         # post-processing pitch shift in semitones, applied after F0 modification
RVC_F0_METHOD      = "rmvpe"   # fcpe | rmvpe | crepe
RVC_INDEX_PATH     = "rvc/models/pretraineds/custom/arona.index"        
RVC_INDEX_RATE     = 0.60      # 0-1, how much of the original timbre to keep vs the target
RVC_PROTECT        = 0.43
RVC_CHUNK_SIZE     = 256       # ms, smaller = lower latency but more CPU+GPU usage
RVC_EMBEDDER_MODEL = "contentvec"

# Server settings for RVC Applio
RVC_APPLIO_HOST    = "127.0.0.1"
RVC_APPLIO_PORT    = 6969
RVC_APPLIO_SR      = 48000


# ── Text-to-Speech (TTS) ─────────────────────────────────────

API_URL = "http://127.0.0.1:9880"
GPT_MODEL_PATH = "GPT_weights_v2ProPlus/arona-new-e50.ckpt"#"GPT_weights_v2Pro/arona-e20.ckpt"
SOVITS_MODEL_PATH = "SoVITS_weights_v2ProPlus/arona-new_e25_s300.pth"#"SoVITS_weights_v2Pro/arona_e25_s175.pth" #just testing 

# Emotion refs: tag `[emotion]` trong text TTS -> chon 1 ref ngau nhien trong list cua emotion do.
# `[default]` = TTS_DEFAULT_EMOTION. Ref dat o ttsapi/output/slicer_opt/ (ref_path tinh tu thu muc ttsapi).
TTS_DEFAULT_EMOTION = "neutral"
TTS_REFS = {
    "neutral": [
        {
            "ref_path": "output/slicer_opt/2.wav_0011208960_0011442560.wav",
            "prompt_text": "さらに、今回の降臨大祭では、降臨大祭特設ホームページが開設されます。",
            "prompt_lang": "ja",
        },
    ],
    "happy": [
        {
            "ref_path": "output/slicer_opt/2.wav_0001079040_0001239040.wav",
            "prompt_text": "先生こんにちは。アロナチャンネル特別版のお時間です。",
            "prompt_lang": "ja",
        },
    ],
    "excited": [
        {
            "ref_path": "output/slicer_opt/2.wav_0018751680_0018960320.wav",
            "prompt_text": "あとはノアさん!ノアさんはどんな活躍を見せてくれるんでしょうか?",
            "prompt_lang": "ja",
        },
    ],
    "warm": [
        {
            "ref_path": "output/slicer_opt/2.wav_0012851200_0012992320.wav",
            "prompt_text": "先生はご自分に合った形で手に入れてくださいね",
            "prompt_lang": "ja",
        },
    ],
    "worried": [
        {
            "ref_path": "output/slicer_opt/2.wav_0015770240_0016010560.wav",
            "prompt_text": "SRT特殊学園は現在少し立ち位置が微妙な学校なので心配していたんですが",
            "prompt_lang": "ja",
        },
    ],
    "shy": [
        {
            "ref_path": "output/slicer_opt/2.wav_0021707840_0021864640.wav",
            "prompt_text": "あ、コホン、他には…そうですね…",
            "prompt_lang": "ja",
        },
    ],
    "playful": [
        {
            "ref_path": "output/slicer_opt/2.wav_0022026240_0022163840.wav",
            "prompt_text": "どうでしょう?上手くないですか?えへへ",
            "prompt_lang": "ja",
        },
    ],
    "longing": [
        {
            "ref_path": "output/slicer_opt/2.wav_0019301440_0019460480.wav",
            "prompt_text": "運動会に参加したいなぁかけっこ",
            "prompt_lang": "ja",
        },
    ],
    "surprised": [
        {
            "ref_path": "output/slicer_opt/2.wav_0002554560_0002720000.wav",
            "prompt_text": "芸術の秋ちょっと待ってくださいね",
            "prompt_lang": "ja",
        },
    ],
    "tsundere": [
        {
            "ref_path": "output/slicer_opt/2.wav_0002278400_0002402240.wav",
            "prompt_text": "ではなくて、ほら、先生",
            "prompt_lang": "ja",
        },
    ],
}

# Fallback neu TTS_REFS thieu emotion
TTS_REF = {
    "ref_path": "output/slicer_opt/2.wav_0020727040_0020837440.wav",
    "prompt_text": "どうですか先生? 頑張れそうですか?",
    "prompt_lang": "ja"
}

# Voice window frame height sent to Gemini Live (width = 16:9). 1080 = Full HD rendered natively,
# 720 = the old layout. Lower it on a weak machine.
WINDOW_RES = 720

# Virtual desktop (Xvfb + xfwm4 + panel) for the voice model. False = nothing is started (saves RAM/CPU).
DESKTOP_ENABLED = True
DESKTOP_MAX = 2              # desktops open at the same time
DESKTOP_IDLE_MINUTES = 15    # close a desktop nothing has used for this long

# Name the sandbox's per-workspace uids "arona" (whoami / prompt) through nss_wrapper baked into the image.
SANDBOX_USER_ARONA = True

# Used automatically (for ~30 min) when LIVE_MODEL is rejected, e.g. keys without quota for it.
LIVE_MODEL_FALLBACK = "gemini-2.5-flash-native-audio-preview-12-2025"
# Live context compression: compress when the session holds this many tokens, down to the target.
LIVE_COMPRESS_TRIGGER = 16000
LIVE_COMPRESS_TARGET = 8000
# Chu dong reconnect truoc moc ~8 phut ma server hard-kill mot so model live (vd gemini-3.8-live:
# bi ngat 1008 "Requested entity was not found" va khong bao gio gui goAway). gemini-3.1-flash-live
# khong bi loi nay -> set <= 0 de TAT chu dong reconnect.
LIVE_PROACTIVE_RECONNECT = 0         # giay giua cac lan chu dong resume reconnect; <= 0 = tat
LIVE_PROACTIVE_IDLE_QUIET = 1.5      # seconds of silence on both sides to count as idle
LIVE_PROACTIVE_AWAIT_CAP = 30.0      # stop waiting for a model reply after this many seconds
LIVE_PROACTIVE_MAX_WAIT = 60.0       # cho call ranh toi da nay (giay), het han van reconnect de kip truoc moc ~8 phut

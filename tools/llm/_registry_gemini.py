"""Registry entries for Google Gemini providers.

Split out of ``model_registry``; entries are unchanged and the facade merges
them back in the original provider order.
"""

from __future__ import annotations

from ._registry_schema import CAP_RESEARCH_WEB, NOTE_PREVIEW_LIMITS, ProviderEntry

PROVIDERS: dict[str, ProviderEntry] = {
    # ── Gemini (Google) ───────────────────────────────────────────────────────
    # 4 keys: GEMINI_API_KEY + GEMINI_API_KEY_2 working; _0 and _1 hit RPM (reset ~1 min)
    # Free tier limits are per-key; 2 working keys = 2x capacity
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "auth_env": "GEMINI_API_KEY,GEMINI_API_KEY_0,GEMINI_API_KEY_1,GEMINI_API_KEY_2",
        "status": "working",
        "note": "2/4 keys active (KEY_0 + KEY_1 hit RPM, auto-reset ~49s). 50 models including Gemini 3.x, Veo 3.1, Imagen 4, Lyria 3.",
        "models": [
            # ── Flash (workhorse) ──────────────────────────────────────────────
            {
                "id": "gemini-2.5-flash",
                "capability": "chat",
                "status": "working",
                "context_k": 1048,
                "rate_limit": {"rpm": 10, "tpm": 250_000, "rpd": 500},
            },
            {
                "id": "gemini-2.5-flash-lite",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 30, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemini-2.0-flash",
                "capability": "chat",
                "status": "working",
                "context_k": 1048,
                "rate_limit": {"rpm": 15, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemini-2.0-flash-001",
                "capability": "chat",
                "status": "working",
                "context_k": 1048,
                "rate_limit": {"rpm": 15, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemini-2.0-flash-lite",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 30, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemini-2.0-flash-lite-001",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 30, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemini-3.1-flash-lite",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-3.1-flash-lite-preview",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-3.5-flash",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-flash-latest",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": "alias; same limits as current flash"},
            },
            {
                "id": "gemini-flash-lite-latest",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": "alias; same limits as current flash-lite"},
            },
            # ── Pro ────────────────────────────────────────────────────────────
            {
                "id": "gemini-2.5-pro",
                "capability": "chat",
                "status": "working",
                "context_k": 1048,
                "rate_limit": {"rpm": 5, "tpm": 100_000, "rpd": 25},
            },
            {
                "id": "gemini-3-pro-preview",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-3.1-pro-preview",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-3.1-pro-preview-customtools",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": "preview with custom tools"},
            },
            {
                "id": "gemini-pro-latest",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": "alias; same limits as current pro"},
            },
            # ── Flash experimental / preview ────────────────────────────────────
            {
                "id": "gemini-3-flash-preview",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            {
                "id": "gemini-2.5-computer-use-preview-10-2025",
                "capability": "chat",
                "status": "working",
                "note": "computer-use capability",
            },
            {
                "id": "deep-research-preview-04-2026",
                "capability": "chat",
                "status": "working",
                "note": CAP_RESEARCH_WEB,
            },
            {
                "id": "deep-research-pro-preview-12-2025",
                "capability": "chat",
                "status": "working",
                "note": CAP_RESEARCH_WEB,
            },
            {
                "id": "deep-research-max-preview-04-2026",
                "capability": "chat",
                "status": "working",
                "note": CAP_RESEARCH_WEB,
            },
            {
                "id": "antigravity-preview-05-2026",
                "capability": "chat",
                "status": "working",
                "note": "preview model May 2026",
            },
            {
                "id": "nano-banana-pro-preview",
                "capability": "chat",
                "status": "working",
                "note": "preview model",
            },
            # ── Gemma ──────────────────────────────────────────────────────────
            {
                "id": "gemma-4-31b-it",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"rpm": 30, "tpm": 1_000_000, "rpd": 1500},
            },
            {
                "id": "gemma-4-26b-a4b-it",
                "capability": "chat",
                "status": "working",
                "rate_limit": {"note": NOTE_PREVIEW_LIMITS},
            },
            # ── Robotics ──────────────────────────────────────────────────────
            {
                "id": "gemini-robotics-er-1.5-preview",
                "capability": "chat",
                "status": "working",
                "note": "robotics/embodied reasoning",
            },
            {
                "id": "gemini-robotics-er-1.6-preview",
                "capability": "chat",
                "status": "working",
                "note": "robotics/embodied reasoning",
            },
            # ── Embedding ──────────────────────────────────────────────────────
            {
                "id": "gemini-embedding-001",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"rpm": 5, "tpm": 100_000},
            },
            {
                "id": "gemini-embedding-2-preview",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": "preview"},
            },
            {
                "id": "gemini-embedding-2",
                "capability": "embed",
                "status": "working",
                "rate_limit": {"note": "latest; limits not published"},
            },
            {
                "id": "aqa",
                "capability": "embed",
                "status": "working",
                "note": "attributed question answering",
            },
            # ── Vision / Image ──────────────────────────────────────────────────
            {
                "id": "gemini-2.5-flash-image",
                "capability": "vision",
                "status": "working",
                "rate_limit": {"note": "preview"},
            },
            {
                "id": "gemini-3-pro-image-preview",
                "capability": "vision",
                "status": "working",
                "note": "image generation + understanding",
            },
            {
                "id": "gemini-3.1-flash-image-preview",
                "capability": "vision",
                "status": "working",
                "note": "image generation",
            },
            {
                "id": "imagen-4.0-generate-001",
                "capability": "image",
                "status": "working",
                "note": "Imagen 4",
            },
            {
                "id": "imagen-4.0-ultra-generate-001",
                "capability": "image",
                "status": "working",
                "note": "Imagen 4 Ultra",
            },
            {
                "id": "imagen-4.0-fast-generate-001",
                "capability": "image",
                "status": "working",
                "note": "Imagen 4 Fast",
            },
            # ── Video (Veo) ────────────────────────────────────────────────────
            {
                "id": "veo-2.0-generate-001",
                "capability": "video",
                "status": "working",
                "note": "Veo 2 video gen",
            },
            {
                "id": "veo-3.0-generate-001",
                "capability": "video",
                "status": "working",
                "note": "Veo 3 video gen",
            },
            {
                "id": "veo-3.0-fast-generate-001",
                "capability": "video",
                "status": "working",
                "note": "Veo 3 fast",
            },
            {
                "id": "veo-3.1-generate-preview",
                "capability": "video",
                "status": "working",
                "note": "Veo 3.1 preview",
            },
            {
                "id": "veo-3.1-fast-generate-preview",
                "capability": "video",
                "status": "working",
                "note": "Veo 3.1 fast preview",
            },
            {
                "id": "veo-3.1-lite-generate-preview",
                "capability": "video",
                "status": "working",
                "note": "Veo 3.1 lite preview",
            },
            # ── Audio / TTS ────────────────────────────────────────────────────
            {
                "id": "gemini-2.5-flash-preview-tts",
                "capability": "tts",
                "status": "working",
                "rate_limit": {"note": "preview"},
            },
            {
                "id": "gemini-2.5-pro-preview-tts",
                "capability": "tts",
                "status": "working",
                "rate_limit": {"note": "preview"},
            },
            {
                "id": "gemini-3.1-flash-tts-preview",
                "capability": "tts",
                "status": "working",
                "note": "preview",
            },
            {
                "id": "gemini-2.5-flash-native-audio-latest",
                "capability": "tts",
                "status": "working",
                "note": "native audio dialog",
            },
            {
                "id": "gemini-2.5-flash-native-audio-preview-09-2025",
                "capability": "tts",
                "status": "working",
                "note": "native audio dialog preview",
            },
            # ── Music (Lyria) ──────────────────────────────────────────────────
            {
                "id": "lyria-3-clip-preview",
                "capability": "audio",
                "status": "working",
                "note": "Lyria 3 music clip",
            },
            {
                "id": "lyria-3-pro-preview",
                "capability": "audio",
                "status": "working",
                "note": "Lyria 3 music pro",
            },
        ],
    },
}

"""Registry entries for local-inference (ONNX, Windows AI, Ollama, LM Studio) providers.

Split out of ``model_registry``; entries are unchanged and the facade merges
them back in the original provider order.
"""

from __future__ import annotations

from ._registry_schema import NOTE_AIGALLERY_GPU, ProviderEntry, _LM_STUDIO_BASE_URL

PROVIDERS: dict[str, ProviderEntry] = {
    # ── Local ONNX (aigallery cache — ~/.cache/aigallery) ────────────────────────
    # 9 downloaded, 11 in catalog. Via OnnxRuntimeGenAI. No rate limits.
    # HuggingFace repos cloned by AI Dev Gallery app (microsoft/ai-dev-gallery).
    "local_onnx": {
        "base_url": "local://onnx",
        "auth_env": "",
        "status": "working",
        "note": "9 downloaded ONNX models in ~/.cache/aigallery. No API key required.",
        "models": [
            # ── Phi-4 Mini — DOWNLOADED ────────────────────────────────────────
            {
                "id": "local:phi4-cpu",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--Phi-4-mini-instruct-onnx / cpu-int4-rtn-block-32-acc-level-4",
            },
            # ── Phi-4 catalog (not downloaded) ────────────────────────────────
            {
                "id": "local:phi4",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            {
                "id": "local:phi4mini",
                "capability": "chat",
                "status": "trial",
                "note": "aigallery catalog — generic alias, needs download",
            },
            {
                "id": "local:phi4-gpu",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            # ── Phi-3.5 — DOWNLOADED ──────────────────────────────────────────
            {
                "id": "local:phi3.5-cpu",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--Phi-3.5-mini-instruct-onnx / cpu-int4-awq-block-128-acc-level-4",
            },
            {
                "id": "local:phi3.5-vision",
                "capability": "vision",
                "status": "working",
                "note": "microsoft--Phi-3.5-vision-instruct-onnx / cpu-int4-rtn-block-32-acc-level-4",
            },
            # ── Phi-3.5 catalog ───────────────────────────────────────────────
            {
                "id": "local:phi3.5",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            # ── Phi-3 — DOWNLOADED ────────────────────────────────────────────
            {
                "id": "local:phi3-cpu",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--Phi-3-mini-4k-instruct-onnx / cpu-int4-rtn-block-32",
            },
            {
                "id": "local:phi3-medium-cpu",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--Phi-3-medium-4k-instruct-onnx-cpu / cpu-int4-rtn-block-32-acc-level-4",
            },
            # ── Phi-3 catalog ─────────────────────────────────────────────────
            {
                "id": "local:phi3",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            {
                "id": "local:phi3-cpu-acc1",
                "capability": "chat",
                "status": "trial",
                "note": "aigallery catalog — higher acc level, needs download",
            },
            {
                "id": "local:phi3-dml",
                "capability": "chat",
                "status": "trial",
                "note": "aigallery catalog — DirectML, needs download",
            },
            {
                "id": "local:phi3-medium",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            # ── Mistral — DOWNLOADED ──────────────────────────────────────────
            {
                "id": "local:mistral-cpu",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--mistral-7b-instruct-v0.2-ONNX / cpu-int4-rtn-block-32",
            },
            {
                "id": "local:mistral-cpu-acc1",
                "capability": "chat",
                "status": "working",
                "note": "microsoft--mistral-7b-instruct-v0.2-ONNX / cpu-int4-rtn-block-32-acc-level-4",
            },
            # ── Mistral catalog ───────────────────────────────────────────────
            {
                "id": "local:mistral",
                "capability": "chat",
                "status": "trial",
                "note": NOTE_AIGALLERY_GPU,
            },
            {
                "id": "local:mistral-7b",
                "capability": "chat",
                "status": "trial",
                "note": "aigallery catalog — generic alias, needs download",
            },
            {
                "id": "local:mistral-dml",
                "capability": "chat",
                "status": "trial",
                "note": "aigallery catalog — DirectML, needs download",
            },
            # ── Embeddings — DOWNLOADED ───────────────────────────────────────
            {
                "id": "local:minilm-l6",
                "capability": "embed",
                "status": "working",
                "note": "sentence-transformers--all-MiniLM-L6-v2 / onnx/model.onnx",
            },
            {
                "id": "local:minilm-l12",
                "capability": "embed",
                "status": "working",
                "note": "sentence-transformers--all-MiniLM-L12-v2 / onnx/model.onnx",
            },
        ],
    },
    # ── AI Toolkit (VS Code Extension — ONNX + QNN) ───────────────────────────
    # Served via VS Code AI Toolkit extension. Model IDs prefixed "aitk:".
    # QNN (Qualcomm NPU) acceleration available on supported hardware.
    "ai_toolkit": {
        "base_url": "local://aitk",
        "auth_env": "",
        "status": "working",
        "note": "11 models via VS Code AI Toolkit (ONNX/QNN + SD image gen). No key required.",
        "models": [
            # ── Language models ───────────────────────────────────────────────
            {
                "id": "aitk:phi-4-generic-cpu",
                "capability": "chat",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-generic-cpu-1 — phi-4-medium cpu-int4-rtn-block-32-acc-level-4 (full Phi-4, 14.7B)",
            },
            {
                "id": "aitk:phi-4-mini-instruct",
                "capability": "chat",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-mini-instruct-generic-cpu-5/v5",
            },
            {
                "id": "aitk:phi-4-mini-reasoning",
                "capability": "chat",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-mini-reasoning-generic-cpu-3/v3",
            },
            {
                "id": "aitk:phi-4-reasoning-14.7b-qnn",
                "capability": "chat",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-reasoning-14.7b-qnn — QNN NPU shards + SD image gen bundle",
            },
            # ── Image generation (bundled in Phi-4-reasoning-14.7b-qnn folder) ─────
            {
                "id": "aitk:stable-diffusion-3.5-large",
                "capability": "image",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-reasoning-14.7b-qnn/stable-diffusion-3.5-large_amdgpu — AMD GPU",
            },
            {
                "id": "aitk:stable-diffusion-3-medium",
                "capability": "image",
                "status": "working",
                "note": "~/.aitk/models/Microsoft/Phi-4-reasoning-14.7b-qnn/stable-diffusion-3-medium_amdgpu — AMD GPU",
            },
            {
                "id": "aitk:realmodelbase-lcm",
                "capability": "image",
                "status": "working",
                "note": "~/.aitk/.../Phi-4-reasoning-14.7b-qnn/RealModelBase-LCM-amuse — Amuse ControlNet",
            },
            {
                "id": "aitk:realistic-lcm",
                "capability": "image",
                "status": "working",
                "note": "~/.aitk/.../Phi-4-reasoning-14.7b-qnn/Realistic-LCM-amuse — Amuse ControlNet",
            },
            {
                "id": "aitk:absolutereality-v181",
                "capability": "image",
                "status": "working",
                "note": "~/.aitk/.../Phi-4-reasoning-14.7b-qnn/AbsoluteReality_v181-amuse — Amuse ControlNet",
            },
            {
                "id": "aitk:dreamshaper-lcm",
                "capability": "image",
                "status": "trial",
                "note": "~/.aitk/.../Phi-4-reasoning-14.7b-qnn/Dreamshaper-LCM-amuse — controlnet still downloading",
            },
            # ── OCI registry entries (not runnable, listed by bridge) ─────────────
            {
                "id": "aitk:blobs",
                "capability": "registry",
                "status": "working",
                "note": "OCI blob registry entry",
            },
            {
                "id": "aitk:manifests",
                "capability": "registry",
                "status": "working",
                "note": "OCI manifest registry entry",
            },
        ],
    },
    # ── Windows AI (system NPU/WinML — Copilot+ PC, Windows 11 24H2+) ───────────
    # System-level models deployed via Windows Update (WindowsApps packages).
    # AMD XDNA2 NPU (Strix / Ryzen AI 300) via VitisAI EP. CPU fallback available.
    # Access via Windows.AI.* WinRT APIs or Windows ML runtime. No API key.
    "windows_ai": {
        "base_url": "local://winrt",
        "auth_env": "",
        "status": "working",
        "note": "Copilot+ PC system AI. AMD XDNA2 NPU (VitisAI). No key required.",
        "models": [
            # ── Language (Phi Silica / WinML NPU) ────────────────────────────
            {
                "id": "windows_ai:phi-3.6-npu",
                "capability": "chat",
                "status": "working",
                "note": "WindowsWorkload.LanguageModel.Data.1 — phi3_6_transformer_wmpa16.quant, WinML NPU/CPU",
            },
            # ── Image generation (SD VitisAI — AMD NPU Strix) ────────────────
            {
                "id": "windows_ai:stable-diffusion-stx",
                "capability": "image",
                "status": "working",
                "note": "WindowsWorkload.ImageGenerator.Data.Stx.1 — SD unet VitisAI, AMD XDNA2 NPU",
            },
            {
                "id": "windows_ai:stable-diffusion-stx-canny",
                "capability": "image",
                "status": "working",
                "note": "WindowsWorkload.ImageGenerator.Data.Stx.1 — SD + ControlNet canny, XDNA2 NPU",
            },
            {
                "id": "windows_ai:stable-diffusion-stx-scribble",
                "capability": "image",
                "status": "working",
                "note": "WindowsWorkload.ImageGenerator.Data.Stx.1 — SD + ControlNet scribble, XDNA2 NPU",
            },
            {
                "id": "windows_ai:stable-diffusion-stx-inpainting",
                "capability": "image",
                "status": "working",
                "note": "WindowsWorkload.ImageGenerator.Data.Stx.1 — SD + ControlNet inpainting, XDNA2 NPU",
            },
            {
                "id": "windows_ai:image-generator",
                "capability": "image",
                "status": "working",
                "note": "Microsoft.ImageGenerationExtension — sd/unet_sd.quant.onnxe, system image gen",
            },
        ],
    },
    # ── Windows AI Foundry (ONNX — ~/.foundry/cache/models) ─────────────────────
    # Azure ML ONNX models downloaded via AI Dev Gallery v2 / Windows AI Foundry.
    # Inference via Windows AI Foundry SDK (inference_model.json). No API key.
    "windows_foundry": {
        "base_url": "local://foundry",
        "auth_env": "",
        "status": "working",
        "note": "3 ONNX models in ~/.foundry/cache/models/Microsoft. No key required.",
        "models": [
            {
                "id": "foundry:Phi-4-mini-instruct-generic-cpu",
                "capability": "chat",
                "status": "working",
                "note": "CPU int4, 4.9 GB, v5 — Phi-4-mini-instruct-generic-cpu-5/v5",
            },
            {
                "id": "foundry:phi-4-mini-instruct-vitis-npu",
                "capability": "chat",
                "status": "working",
                "note": "VitisAI NPU, 3.7 GB, v2 — phi-4-mini-instruct-vitis-npu-2/v2",
            },
            {
                "id": "foundry:qwen3-0.6b-generic-cpu",
                "capability": "chat",
                "status": "working",
                "note": "CPU int4, Qwen3 0.6B, v3 — qwen3-0.6b-generic-cpu-3/v3",
            },
        ],
    },
    # ── Ollama (local) ────────────────────────────────────────────────────────
    "ollama": {
        "base_url": "http://localhost:11434",
        "auth_env": "",
        "status": "working",
        "note": "Local inference. No rate limits. Hardware-bound throughput.",
        "models": [
            {
                "id": "gemma4:31b",
                "capability": "chat",
                "status": "working",
                "note": "19.9 GB",
            },
            {
                "id": "hf.co/lmstudio-community/Qwen3.6-27B-GGUF:Q8_0",
                "capability": "chat",
                "status": "working",
                "note": "29.5 GB Q8_0",
            },
            {
                "id": "hf.co/lmstudio-community/Qwen3.6-27B-GGUF:Q4_K_M",
                "capability": "chat",
                "status": "working",
                "note": "17.5 GB Q4_K_M",
            },
            {
                "id": "qwen3-coder:30b",
                "capability": "code",
                "status": "working",
                "note": "18.6 GB",
            },
        ],
    },
    # ── LM Studio (local) ─────────────────────────────────────────────────────
    "lm_studio": {
        "base_url": _LM_STUDIO_BASE_URL,
        "auth_env": "LM_STUDIO_BASE_URL",
        "status": "working",
        "note": "Local inference server. No rate limits. Hardware-bound throughput.",
        "models": [
            # ── Chat / reasoning ──────────────────────────────────────────────
            {
                "id": "qwen/qwen3.5-35b-a3b-uncensored",
                "capability": "chat",
                "status": "working",
                "note": "~/Downloads/Qwen3.5-35B-A3B-Uncensored-HauhauCS-Aggressive-Q8_0.gguf — MoE 35B/3B active",
            },
            {
                "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
                "capability": "chat",
                "status": "working",
                "note": "~/.models/lmstudio-community/nemotron-3-nano-omni-30b-a3b-reasoning-gguf / Q4_K_M",
            },
            {
                "id": "nvidia/nemotron-3-nano-4b",
                "capability": "chat",
                "status": "working",
                "note": "~/.models/lmstudio-community/NVIDIA-Nemotron-3-Nano-4B-GGUF / Q4_K_M",
            },
            {
                "id": "deepseek/deepseek-r1-0528-qwen3-8b",
                "capability": "code",
                "status": "working",
                "note": "~/.models/lmstudio-community/DeepSeek-R1-0528-Qwen3-8B-GGUF / Q4_K_M",
            },
            {
                "id": "llama3.3-8b-instruct-thinking-heretic-uncensored-claude-4.5-opus-high-reasoning-i1",
                "capability": "chat",
                "status": "working",
                "note": "~/.models/mradermacher/Llama3.3-8B-Instruct-Thinking-Heretic-Uncensored-.../ i1-Q6_K",
            },
            {
                "id": "llama-3.2-1b-instruct",
                "capability": "chat",
                "status": "working",
                "note": "~/.models/hugging-quants/Llama-3.2-1B-Instruct-Q8_0-GGUF / Q8_0",
            },
            {
                "id": "qwen2.5-0.5b-instruct",
                "capability": "chat",
                "status": "working",
                "note": "~/.models/lmstudio-community/Qwen2.5-0.5B-Instruct-GGUF / Q8_0",
            },
            # ── Vision (main weights + mmproj projector confirmed) ────────────
            {
                "id": "google/gemma-4-31b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/gemma-4-31B-it-GGUF / Q4_K_M + mmproj BF16",
            },
            {
                "id": "qwen/qwen3.6-27b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/Qwen3.6-27B-GGUF / Q4_K_M + mmproj BF16",
            },
            {
                "id": "google/gemma-4-26b-a4b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/gemma-4-26B-A4B-it-GGUF / Q4_K_M + mmproj BF16",
            },
            {
                "id": "google/gemma-4-e4b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/gemma-4-E4B-it-GGUF / Q8_0 + Q4_K_M + mmproj BF16",
            },
            {
                "id": "qwen/qwen3.5-9b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/Qwen3.5-9B-GGUF / Q4_K_M + mmproj BF16",
            },
            {
                "id": "google/gemma-3-12b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/gemma-3-12b-it-GGUF / Q4_K_M + mmproj F16",
            },
            {
                "id": "google/gemma-3-4b",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/gemma-3-4b-it-GGUF / Q4_K_M + mmproj F16",
            },
            {
                "id": "zai-org/glm-4.6v-flash",
                "capability": "vision",
                "status": "working",
                "note": "~/.models/lmstudio-community/GLM-4.6V-Flash-GGUF / Q4_K_M + mmproj F16",
            },
            # ── Embeddings ────────────────────────────────────────────────────
            {
                "id": "text-embedding-nomic-embed-text-v1.5",
                "capability": "embed",
                "status": "working",
                "note": "~/.lmstudio/.internal/bundled-models/nomic-ai/nomic-embed-text-v1.5-GGUF / Q4_K_M",
            },
            # ── TTS ───────────────────────────────────────────────────────────
            {
                "id": "qwen3-1.7b-multilingual-tts",
                "capability": "tts",
                "status": "working",
                "note": "~/.models/mradermacher/Qwen3-1.7B-Multilingual-TTS-GGUF / Q8_0",
            },
            {
                "id": "tts",
                "capability": "tts",
                "status": "working",
                "note": "LM Studio built-in TTS server endpoint",
            },
        ],
    },
}

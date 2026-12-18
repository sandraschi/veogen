# Changelog

## [Unreleased]

### Added
- FLUX 3.1 Video (Black Forest Labs) as an optional second video provider: `app/services/bfl_media.py`,
  `provider="bfl"` on the MCP `generate_video` tool and on `POST /api/v1/video/generate`. 5-20 s clips
  with synchronized audio, `hd`/`fhd`/`qhd`/`uhd`, `quality`/`fast` modes, up to 8 image/video/audio
  `references`, or a `start_frame`. Needs `BFL_API_KEY`. Jobs use the same store as Google clips, so
  the Jobs page lists and plays them. Google stays the default provider.

## [Unreleased] - 2026-12-16

### Added
- `app/services/google_media.py`: video, image and music generation directly on the Gemini API.
- Video jobs are saved and listed on the Jobs page, with preview, download and delete. Its routes did not exist before.
- Image editing, several images per request, 1K/2K/4K sizes and OCR now work. Cost hints on the Video and Images pages.

### Changed
- Video and Movie Maker use `gemini-omni-1.2-flash`. Google shut the Veo 3.1 preview models down on 2026-10-22, so
  Movie Maker had stopped working. Clips are 3-15 s in 16:9 or 9:16; the lite/standard tier is gone, 360p is the cheap option.
  Settings: `VIDEO_MODEL` replaces `VEO_MODEL`, `VEO_LITE_MODEL` and `VEO_MAX_DURATION`.
- Images use `gemini-nano-banana-3` instead of the deprecated `gemini-3.1-flash-image`.
- Films planned at Veo prices are repriced before you confirm them.
- Paid calls (video, image, speech, music) are sent once. By default the Google SDK sends a failed request up to
  four times, and after a timeout that could bill several generations.
- Music uses `lyria-4` instead of `lyria-3.5` and `lyria-3-clip-preview`. `LYRIA_CLIP_MODEL` is gone.
  Clients pin `v1beta` and a 600 s timeout; Lyria 4 needs a long one. Songs are at least 45 s.
- Movie cost estimate: the score costs $0.10 at any length.

### Fixed
- Music, video and image generation relied on a Gemini CLI tool and a media server on port 3000 that this repo does
  not run. The MCP `generate_*` tools returned `provider_not_wired`; all three work now.
- Music, Video, Images and Chat pages called addresses that do not exist (`/api/music/generate` and similar), sent no
  login token and read the wrong response fields. The Images page also crashed on a missing icon import.
- The Music page plays and downloads the generated track; the player used to be decoration.

### Removed
- `app/services/music/lyria_service.py`, `veo_service.py` and `imagen_service.py`: unused, and they returned invented or
  sample URLs. Also the unused `image_service_layer.py`, whose import was broken.

### Not verified
- No live call has been made yet: tests run the real google-genai SDK against a local stub server.

## [3.2.0] - 2026-10-13

### Models
- One model registry in `backend/app/config.py`, verified against
  ai.google.dev/gemini-api/docs/models: `gemini-3.8-flash` (default text),
  `gemini-3.1-pro-preview`, `gemini-3.5-flash-lite`, `gemini-3.8-flash-tts`,
  `veo-3.1-generate-preview` / `veo-3.1-lite-generate-preview`, `lyria-3.5` /
  `lyria-3-clip-preview`, `gemini-3.1-flash-image`. Shut-down IDs (1.5, 2.0,
  3.0, Imagen 4) removed from all services.
- `google-genai` >= 2.25 (2.30.1 locked) for the Interactions API.

### Local + cloud LLM
- Provider layer (fleet contract, ported from arxiv-mcp): Ollama, LM Studio,
  vLLM, Google, OpenAI, Anthropic, DeepSeek, OpenRouter, Meta, Groq, Mistral.
  Routes `/api/llm/*` + `/api/settings/llm`; keys write-only.
- Chat, movie scripts, book, code, translation and the MCP script tool use the
  provider selected in Settings (default Gemini Flash).
- Settings: "Text AI (local + cloud)" panel with provider cards.

### Movie production workflow
- Plan (LLM shot list + priced estimate) -> produce (Veo clips, TTS narration,
  Lyria score, ffmpeg stitch) as a background job with progress, cancel and
  resume; produce requires `confirm_cost`. REST `/api/v1/movie/productions*`,
  MCP `movie_production`, rewritten Movie Maker page.

### Fixes
- Lyria provider returned a fixed sample URL as success; movie script fallback
  returned a canned template; legacy Veo/Gemini video path wrote placeholder
  bytes as `.mp4`. All removed - failures are reported.
- `book` / `code` endpoints awaited a sync method (TypeError on every call).
- `.gitignore` to fleet standard; `frontend/biome.json` key fixed so the lint
  gate runs (reports 389 pre-existing findings).

## [3.1.1-salvage] - 2026-08-04

### Salvage (Phases 0-4)
- **Decontaminated**: purged committed secrets (API keys, login creds, emails,
  user DB) from git history; rotated-key reminder in `.env.example`
- **Rewired**: 19 endpoint modules mounted under `/api/v1` (were orphaned -
  app served 0 API routes); SQLite replaces the unwired Postgres/Redis/Celery
  stack; `init_db()` enabled
- **Ports**: 7655/4700/10730/10731 → **11150/11151** everywhere (10730 was
  registered to another fleet repo)
- **Real features**: movie script generation via Gemini (no more client-side
  mock scripts); lazy provider so the app boots without a key; honest
  provider-not-wired errors instead of simulated media output
- **Frontend builds**: CRA→Vite (index.html, esbuild jsx, postcss .cjs),
  lucide/heroicons renames, process.env define map, bun migration
- **FastMCP surface**: streamable HTTP at `/mcp` with 6 tools
- **CI**: lint + typecheck + pytest + Playwright e2e on every push
- **Docs**: honest README, llms.txt fixed, glama.json

## [3.1.0-industrial] - 2026-04-18

### 🚀 Industrial Revolution
- **SOTA Stack Migration**: Upgraded total infrastructure to April 2026 standards.
- **Frontend Vite Migration**: Removed `create-react-app` in favor of Vite 5 (10x faster HMR).
- **React 18.3+**: Modernized core components and hooks.
- **Fleet Port Standardization**: Shifted backend to `10730` and frontend to `10731` for Registry compliance.

### 🤖 AI Models (v3.1)
- **Gemini 3.1 Pro/Flash**: Complete integration with thinking-level controls.
- **Nano Banana 2**: Implemented the new Gemini 3.1 Flash Image model for ultra-fast Image generation with search grounding.
- **Flash TTS**: Native Gemini 3.1 TTS integration with natural prosody and audio tags.
- **Veo 3.1**: Advanced video generation with cinematic continuity.
- **Lyria 3**: High-fidelity music composition system.

### 🎨 Design & UX
- **Glassmorphism Premium**: Total UI overhaul using modern translucent design tokens.
- **Studio Hierarchy**: Streamlined the 25+ legacy routes into the "Big Four" core studios and a collapsible "Lab" for experimental tools.
- **Motion System**: Implemented high-fidelity Framer Motion transitions.

### 🛠️ Tooling & DX
- **Biome Integration**: Strict linting and formatting for the frontend (0-error standard).
- **FastMCP 3.2**: Upgraded MCP integration for modern bridge protocols.
- **JUST / PS1 Start**: Standardized startup patterns.

### 🧹 The Great Purge
- Deleted 30+ junk files (`_broken`, `_backup`, `_corrupted`).
- Archived "gaslight" placeholder routes.
- Removed legacy `setup.sh`/`setup.bat`.

## [2.0.0] - 2025-10-15
- Legacy "Movie Maker" version. (Outdated)

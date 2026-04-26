# 🎵 Jukebox

A self-hosted music library manager built for collectors, not casual listeners.

This is a tool for people who have spent decades building their own music collection and want to manage it on their own terms — not through a streaming service that decides for them what's worth keeping.

> ⚠️ **Personal project.** Issues and PRs may go unanswered. Use at your own discretion.

[한국어 버전 / Korean version](README_ko.md)

---

## Who is this for?

- People who have been collecting music for many years
- Those who feel streaming services can't fully accommodate their collection
- People with their own folder structures and personal classification philosophies
- Anyone who wants to turn their personal computer into their own music server, accessible from anywhere
- Music lovers who want integrated tools for AI lyrics transcription, singing practice, etc.

**Probably not for you if:**
- You just want to listen to popular new releases (Spotify is more convenient)
- You don't have many of your own music files
- You're uncomfortable with coding or server setup (Plex is easier for general media)

---

## Features

### ✅ Stable

- **Unified mobile/desktop web UI** — Same interface on phone or computer
- **Playlist-based browsing** — Uses standard `.m3u`/`.m3u8` files; compatible with other tools
- **HTTP Range streaming** — Smooth playback on all browsers including iOS Safari
- **AI lyrics transcription** — Auto-generate time-synced lyrics from audio (Gemini or OpenAI Whisper)
- **Multi-language lyrics translation** — Korean · English · Japanese · Chinese · French · German · Italian · Spanish · Portuguese
- **Auto metadata cleanup** — ACRCloud song identification
- **Auto TOP 100 playlist** — Dynamically generated from play counts
- **EQ / tempo / pitch / volume leveling** — Real-time Web Audio processing
- **YouTube video sync** — Watch music videos in sync with your audio
- **Song sharing** — Auto-creates a one-song `.m3u` in `~shared` folder, sends as link via SMS, messengers, email
- **Cloudflare Tunnel ready** — Secure external access without port forwarding

### 🚧 Work in progress

- **Recording** — Basic recording works, but stability and post-processing need work
- **Karaoke / practice mode** — Demucs-based vocal separation, scoring algorithm in development
- **Pitch scoring** — Pitch tracking accuracy still being improved

These work but aren't production-ready. Use at your own risk.

---

## Installation

### 1. System requirements

- **Python 3.10+** (Windows / macOS / Linux)
- **ffmpeg** — Required for audio processing. Download from [ffmpeg.org](https://ffmpeg.org/download.html) and add to PATH, or place `ffmpeg.exe` in the project root.
- **PortAudio** *(optional, for vocal scorer/recorder only)* — Required by PyAudio and sounddevice. On Windows, place `portaudio.dll` in the project root or install via `pip install pyaudio`. On Linux: `sudo apt install portaudio19-dev`. On macOS: `brew install portaudio`.

### 2. Python libraries

```bash
pip install -r requirements.txt
```

Or manually:

```bash
# Core (required)
pip install flask flask-cors python-dotenv requests

# Audio processing (required)
pip install pydub mutagen tinytag numpy

# Lyrics search (optional)
pip install syncedlyrics

# AI provider (at least one required; install all if you want)
pip install google-genai          # for Gemini
pip install anthropic             # for Claude
pip install openai                # for OpenAI

# Vocal separation (optional, for practice mode — heavy)
pip install demucs torch torchaudio
```

### 3. AI provider setup

Jukebox's AI features (lyrics transcription, translation, song commentary) work with **Google Gemini, Anthropic Claude, or OpenAI**. Choose via environment variable:

| AI_PROVIDER | API key env var | Lyrics transcription | Text tasks |
|-------------|-----------------|---------------------|------------|
| `gemini` (default) | `GEMINI_API_KEY` | ✅ Native | ✅ |
| `claude` | `ANTHROPIC_API_KEY` | ❌ Not supported | ✅ |
| `openai` | `OPENAI_API_KEY` | ✅ Whisper | ✅ |

API key signup:
- **Gemini**: https://aistudio.google.com/apikey (generous free tier)
- **Claude**: https://console.anthropic.com (paid)
- **OpenAI**: https://platform.openai.com/api-keys (paid)

Create a `.env` file in the project root:

```bash
AI_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_key_here

# (Optional) ACRCloud — automatic song recognition
ACR_HOST=identify-eu-west-1.acrcloud.com
ACR_ACCESS_KEY=your_acr_key
ACR_ACCESS_SECRET=your_acr_secret
```

> **Note**: Claude doesn't support audio input, so the lyrics transcription feature won't work. All text-based tasks (translation, commentary) work fine. Use Gemini or OpenAI if you need lyrics transcription.

### 4. Music library path

Create `jukebox_path_config.json`:

```json
{ "path": "C:/path/to/your/playlists" }
```

### 5. Run

```bash
python jukebox_server.py
```

Connect from any phone or computer's browser using the URL printed in console.

---

## External access

To listen on the go, [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) is recommended. Free, no router port forwarding, automatic HTTPS.

---

## Getting started — for first-time users

The core model of Jukebox is **folder = playlist**. If you've already organized your music into folders, that structure becomes your playlists. No need to set up a metadata database first.

### 1. Make folders by your own classification

Organize freely:

```
my_music/
├── John_Coltrane/                ← By artist (traditional catalog)
├── 1990s_Brit_Rock/              ← By era/genre (curation)
├── Rainy_Day_Listening/          ← By mood (emotional)
└── 20240315/                     ← By date (music journal)
```

By artist/album for objectivity, or by your own personal references — songs you loved during a certain period, songs from a specific place, songs connected to a particular person. **It's your library, no one else needs to understand it.**

### 2. Set up your library (Admin page — required first step)

**Before using the player, you must create playlists first.** Go to the admin page at `http://<your-ip>:5000/admin`.

In the admin page:
1. Set your music root folder (the folder containing your organized music)
2. Use the "Convert folders to playlists" function to auto-generate `.m3u` files from your folder structure
3. Each folder becomes a playlist; each music file in the folder becomes a track in that playlist

This is a **one-time setup** per folder. Once playlists are created, the main player (`/`) will show them. When you add new folders or songs later, come back to admin to regenerate.

### 3. Listen anywhere

With the server running, connect from any phone or computer's browser. Pick a playlist and the songs play in order.

### 4. Use AI features as needed

Lyrics transcription, translation, metadata cleanup, vocal practice — these are **per-song tools**, used when you want them. No need to apply to the whole library.

### Core philosophy

Jukebox **respects what you already have and how you've organized it.** It doesn't ask you to fit your library into a new metadata system. Your folder structure stays intact, the `.m3u` is a mirror of your folders, and your classification philosophy IS the structure.

A 30-year collector and a beginner can use the same tool. The tool doesn't impose a way of organizing.

---

## Sharing songs

The 🔗 button in the player lets you share a song or playlist with someone else.

- **Just this song** — A one-song playlist is auto-created in the `~shared` folder, the link is shared
- **Whole playlist** — The existing playlist itself is shared

The recipient doesn't need any music files. Your jukebox server streams to them.

Send via: phone (OS share sheet — Messages, WhatsApp, Telegram, etc.), or desktop (copy link / email / KakaoTalk if configured).

---

## Customizing for your workflow

This project is built around one person's usage pattern. Modify freely:

- **`routes/mobile.py`** — Player UI logic
- **`templates/mobile.html`** — Page structure
- **`static/js/mobile.js`** — Player behavior
- **`jukebox_core/db.py`** — Database schema
- **`ai_provider.py`** — AI provider abstraction; add new providers here

Areas you might want to develop: BPM/key/chord analysis, DJ cue points, more accurate pitch scoring, local STT models for transcription, smart playlists, UI internationalization.

---

## Known limitations

- **iOS Safari** — Autoplay blocked, background playback unstable (browser policy)
- **UI in Korean** — Most interface text is Korean; i18n not done
- **Single-user assumption** — No multi-user / permission management
- **Windows-primary development** — Linux/macOS work, but tested less
- **Claude can't transcribe audio** — Only that feature is unavailable

---

## License

(Up to you. MIT or GPL-3.0 are common for personal projects)

---

## The story behind this — one collector's 40 years

Jukebox didn't appear out of nowhere. It's the result of one person's 40 years of music life adapting to each era's technological environment. If you've walked a similar path, parts of this story will probably resonate.

### 1980s — Vinyl in the back-alley record shops

Every payday, the first stop was the city's record-shop district — narrow alleys packed with stores selling imports, licensed releases, and unauthorized pressings. Going once meant coming home with 20–30 LPs at a time, mostly Western rock and jazz. Pink Floyd, Led Zeppelin, ECM jazz — for a young music lover in that era, Western music wasn't just a taste, it was **a longing for another world**. By 1990, I needed a dedicated room for my records, with custom shelving along three walls.

### 1991 — First trip abroad

A six-month work assignment to North America. After hours, the daily routine was visiting record stores. Tower Records, HMV — back catalogs that were impossible to find at home, all in one place. When I left, my luggage was packed full of CDs.

### Late 1990s — From LP to CD

As CDs became dominant, I started buying my LP collection again on CD. Buying the same album twice, technically — but for collectors of that era, it was natural. Better sound, easier to manage, and most of all, **the joy of hearing the same songs through a different medium.**

### 1999 — Emigration

I couldn't bring all those LPs and CDs across an ocean. I converted what I could to digital files, packed as many CDs as fit in a suitcase, and left the rest behind. Even the CDs I brought eventually scattered over the years. **The end of physical collecting, and the moment a digital collector was born.**

That rupture, paradoxically, taught me something crucial: **don't depend on physical media.** From then on, digital files became the primary form.

### 2000s — Digital reconstruction, returning to home country's music

Listening to my home country's music while living abroad wasn't easy. P2P services and digital download stores filled the gap. Songs that got left behind during the move were re-acquired, and new releases from home were discovered there. It wasn't just downloading — it was **a channel back to the sounds of home.**

Interestingly, as I aged, I gravitated more and more toward my home country's music. The Western rock I'd loved as a young man was the music of **the world I dreamed about**. But my home country's music was the music of **the time I had actually lived.** The further I got geographically, the clearer my roots became.

Later, whenever I found a good track on Amazon's MP3 store (popular among collectors for its DRM-free downloads), I'd download it and add it to my collection. Even in the streaming era, **keeping control of my relationship with songs** — that's a collector's instinct.

### 2020s — End of acquisition, beginning of Jukebox

At some point, my collection covered nearly everything within my taste. I still grab the occasional track that catches my ear, but the active collecting era is essentially done. **Not because the passion died — but because the quantitative phase ended and the savoring phase began.**

In that phase, a new desire emerged: **to relate more deeply to what I already have.** Every streaming service I tried felt frustrating for collection management. They're optimized for music discovery and casual consumption — not for handling a decades-long collection through your own classification philosophy.

So I built it myself. Flask, Cloudflare Tunnel, AI APIs — tools that would have been too high a barrier five years ago, but are now accessible enough for individuals. Building on top of my existing folder structure: a mobile UI, AI-powered lyrics, multilingual translation, vocal practice. That's Jukebox.

### What sharing songs really means

The song-sharing feature in this tool, in a way, is a digital recreation of the **cassette Walkman era** — when you'd split a single pair of earbuds with a friend on the school bus, sharing the same song through opposite ears. The intimacy of "this is good, right?" asked silently with eye contact.

After moving abroad in 1999, sharing music with friends back home became impossible in that immediate way. Twenty-five years later, the tool I built bridges that gap. Hearing a song while abroad and sending it to a friend back home who hears the same song — **a small digital handing-over of half an earbud.**

### Why publish this

The classification system in this library is deeply personal. Beyond the objective categories of artist or album, there are folders that function like a music journal — folder names that record **when, in what state of mind, with what feelings I was listening.** Categories only I can decode.

No one can use this exactly as I do. The workflow of a 30-year collector is baked in. But for someone walking a similar path — a longtime collector, an immigrant who had to rebuild a digital library, someone unwilling to give up control over their library in the streaming age — this might be a useful starting point.

Maybe more than the code itself, **the classification approach and usage philosophy** will be the inspiration. Small realizations like "oh, you can organize folders this way," or "my classification doesn't need to make sense to anyone else."

### For just one person

There aren't many people of this type in the world. But if even one fellow traveler finds this tool and uses it as a starting point to relate more deeply to their own collection — that alone is reason enough to publish.

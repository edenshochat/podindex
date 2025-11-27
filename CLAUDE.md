# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Python-based podcast episode downloader and transcriber that:
1. Fetches and downloads media files from RSS feeds
2. Transcribes audio files with speaker diarization using AssemblyAI API

## Setup and Installation

Install dependencies:
```bash
pip install -r requirements.txt
```

For transcription, set up AssemblyAI API key:
```bash
export ASSEMBLYAI_API_KEY="your-api-key-here"
```

## Running Scripts

Download episodes (last 6 months by default):
```bash
python download_episodes.py https://rss.buzzsprout.com/196316.rss
```

Date filtering options:
```bash
python download_episodes.py URL --last 30 --unit days    # Last 30 days
python download_episodes.py URL --last 1 --unit years    # Last year
python download_episodes.py URL --date-range 2024-01-01 2024-12-31  # Specific range
python download_episodes.py URL --all                    # All episodes (no filter)
python download_episodes.py URL --concurrent 10          # 10 concurrent downloads
```

Transcribe all episodes:
```bash
python transcribe_episodes.py
```

Transcribe a single episode:
```bash
python transcribe_episodes.py 1                    # By episode number
python transcribe_episodes.py "001_Episode.mp3"    # By filename
python transcribe_episodes.py "durian"             # By partial name match
```

Additional options:
```bash
python transcribe_episodes.py --force              # Re-transcribe even if already done
python transcribe_episodes.py --skip-srt           # Don't generate SRT subtitle files
python transcribe_episodes.py --concurrent 10      # Process 10 episodes concurrently
python transcribe_episodes.py --output-dir results # Save transcriptions to 'results' directory
python transcribe_episodes.py --no-extract-audio   # Skip audio extraction, upload original files
python transcribe_episodes.py 5 --force            # Force re-transcribe episode 5
```

Search transcripts (CLI):
```bash
export GOOGLE_API_KEY="your-google-api-key"
python search_transcripts.py
```

Search transcripts (TUI - ChatGPT-like interface):
```bash
export GOOGLE_API_KEY="your-google-api-key"
python search_transcripts_tui.py
```

Search transcripts (GUI - Tkinter window):
```bash
export GOOGLE_API_KEY="your-google-api-key"
python search_transcripts_gui.py
```

Search transcripts (GUI with File Search & Citations):
```bash
export GOOGLE_API_KEY="your-google-api-key"
python search_transcripts_gui_filesearch.py                    # Standard mode
python search_transcripts_gui_filesearch.py --debug            # Debug mode with text snippets
python search_transcripts_gui_filesearch.py transcripts/       # Specific directory (auto cache)
python search_transcripts_gui_filesearch.py -s custom.json     # Custom cache file
```

**Per-Directory Caching:**
- Each transcript directory automatically gets its own cache file
- Cache filename based on MD5 hash of absolute path (e.g., `.transcript_search_cache_8d6ace94cf06.json`)
- Switch between directories seamlessly - caches are maintained separately
- Override with `--store-file` / `-s` flag for manual cache control

Enrich transcripts with speaker identification:
```bash
export GOOGLE_API_KEY="your-google-api-key"
python enrich_transcripts.py                        # Process all transcripts/ -> transcripts-with_id/
python enrich_transcripts.py path/to/file.txt       # Process specific file -> speaker_id/
python enrich_transcripts.py 5                      # Process episode 5 -> transcripts-with_id/
python enrich_transcripts.py "interview"            # Process files matching pattern
python enrich_transcripts.py --input-dir podcasts   # Process podcasts/ -> podcasts-with_id/
python enrich_transcripts.py --input-dir podcasts --output-dir identified # Custom output
python enrich_transcripts.py --concurrent 3         # Process 3 episodes in parallel (default: 10)
python enrich_transcripts.py --concurrent 1         # Sequential processing
python enrich_transcripts.py --force                # Force re-process existing files
```

## Code Architecture

### search_transcripts.py
Interactive search using Google Gemini 2.5 Flash:
- `TranscriptSearcher`: Main class for AI-powered search
  - `__init__()`: Initializes Gemini 2.5 Flash with context caching
  - `load_transcripts()`: Loads TXT transcripts from directory (with speaker labels)
  - `upload_transcripts_to_gemini()`: Smart file upload with reuse detection
    - Checks for existing uploaded files (via `genai.list_files()`)
    - Reuses already-uploaded files instead of re-uploading
    - Creates `CachedContent` with system instruction and all files
    - TTL: 1 hour (subsequent queries within 1 hour use cache)
    - Fallback to non-cached model if caching fails
  - `search()`: Fast queries using cached context
    - Temperature: 0.2 for factual accuracy
    - Max output: 8192 tokens for detailed responses
    - Context already cached = much faster response times
  - `interactive_search()`: CLI loop for user interaction
  - `list_episodes()`: Display all loaded episodes with size and word count
  - `show_statistics()`: Display transcript statistics (episodes, size, word count)
  - `cleanup()`: Delete cached content only (keeps uploaded files for reuse)
- Uses Gemini 2.5 Flash (`gemini-2.5-flash-latest-exp`) with:
  - **Context caching API** - Cache uploaded files for 1 hour
  - Code execution tool for advanced data analysis
  - Enhanced file understanding capabilities
  - Multi-document reasoning across all transcripts
- **Caching benefits**:
  - First run: Upload files + create cache (~10-20s for 25 files)
  - Second run: Reuse files + create cache (~2-3s - no upload needed!)
  - Queries within 1 hour: Instant (<1s) - uses cached context
  - Cache expires after 1 hour, but files persist for next session
- **File persistence**:
  - Uploaded files are kept between sessions for faster startup
  - Next run reuses existing files instead of re-uploading
  - Only cached content is deleted (it expires anyway)
  - Files can be manually deleted from Google AI Studio if needed
- TXT files already include speaker labels and formatting

### search_transcripts_tui.py
ChatGPT-like terminal UI using Textual framework:
- `TranscriptChatApp`: Main Textual application
  - Imports and uses `TranscriptSearcher` from `search_transcripts.py`
  - ChatGPT-style interface with user/AI message bubbles
  - Keyboard shortcuts: Ctrl+L (list), Ctrl+S (stats), Ctrl+R (reset), Ctrl+C (quit)
- `Message`: Widget for displaying chat messages
  - User messages styled in cyan with panel borders
  - AI messages styled in green with Markdown rendering support
  - Panel-based layout for clear visual separation
- `ChatContainer`: Scrollable container for chat history
  - Auto-scrolls to bottom when new messages arrive
  - Smooth scrolling animations
- `LoadingIndicator`: Shows "Assistant is thinking..." while waiting for responses
- **Threading**: AI responses fetched in background threads to keep UI responsive
  - Uses `call_from_thread()` for safe UI updates from background threads
  - Non-streaming mode for cleaner TUI experience
- **UI Features**:
  - Status bar showing episode count, cache status, and model info
  - Rich markdown rendering in AI responses
  - Input box at bottom with placeholder text
  - Header with clock and footer with keybindings
  - Welcome message on startup

### search_transcripts_gui.py
Tkinter GUI for desktop window search interface:
- `TranscriptSearcherGUI`: GUI wrapper for TranscriptSearcher functionality
  - Inherits core AI capabilities with custom GUI implementation
  - Desktop window interface with traditional GUI controls
  - Button-based commands: List Episodes, Statistics, Reset Context, Clear Display, Quit
- `ScrolledText`: Main conversation display area
  - Monospace font for consistent formatting
  - Auto-scrolling to show latest messages
  - Supports real-time streaming of AI responses
- `Entry`: Input field for user queries
  - Press Enter to send message
  - Focus set on startup for immediate typing
- **Threading**: Background threads for AI operations
  - Prevents GUI freezing during API calls
  - Thread-safe UI updates using `root.after()`
  - Disable/enable send button during processing
- **UI Layout**:
  - Header with application title
  - Large scrollable conversation area
  - Input field with Send button
  - Action buttons for common commands
  - Status bar showing episode count and processing state
- **Features**:
  - Real-time streaming of AI responses
  - All CLI features accessible via buttons
  - Cross-platform desktop window (works on macOS, Linux, Windows)
  - Clean separation of UI and AI logic

### search_transcripts_gui_filesearch.py
Tkinter GUI with **Gemini File Search Tool** for automatic RAG and citations:
- `TranscriptSearcherGUI`: GUI with File Search backend
  - **Complete migration to File Search API** (no backward compatibility with old file upload)
  - Uses `google.genai.Client` and `types.FileSearch` for RAG
  - Creates dedicated File Search stores per session
  - Automatic grounding metadata with citations
  - **Citation filtering** by usage strength (only shows sources actually cited in response)
- **File Search Integration**:
  - `create_file_search_store()`: Creates persistent storage for transcript chunks
  - `upload_transcripts_to_file_search()`: Uploads files with custom chunking config
    - Chunk size: 500 tokens (optimized for podcast transcripts)
    - Overlap: 50 tokens for context continuity
  - `chat()`: Queries File Search store with automatic grounding
    - Returns `grounding_metadata` with source chunks
    - Extracts citations from API response
- **Citation System**:
  - `process_and_display_citations()`: Parses grounding metadata with intelligent filtering
    - Extracts `grounding_chunks` (source document sections)
    - Extracts `grounding_supports` (text-to-source mappings)
    - **Filters by citation strength**: Only shows sources actually used in response
    - Counts how many times each chunk is cited
    - Builds sources legend at bottom of each response
  - **Sources Legend Format**:
    - `📚 SOURCES (cited in response):` header in purple
    - `[1] Episode_Name (cited 3x)` - numbered citations with usage count
    - Debug mode: Shows 200-char text snippets from each source
  - **Citation Filtering** (configurable in code):
    - `min_citations=0`: Show all retrieved chunks (even unused ones)
    - `min_citations=1` (default): Show only chunks cited in response
    - `min_citations=2+`: Show only heavily-cited sources
    - Example: With `top_k=10`, typically 8-10 sources are cited, 0-2 unused
- **Debug Mode** (`--debug` flag):
  - Enables verbose logging to stdout
  - Displays actual text excerpts used from transcripts
  - Shows source chunks with indented snippet preview
  - Format: `└─ "snippet text..."`
- **UI Features**:
  - Sidebar with episode selection (checkbox-based filtering)
  - Collapsible sidebar for more screen space
  - Apply Selection button to reload with chosen episodes
  - Citation tags with purple styling for visual distinction
  - Stateless queries (no conversation history - each query is independent)
- **Store Management**:
  - Stores persist until manually deleted
  - Reload creates new store (deletes old one)
  - Force delete on reload to prevent storage bloat
- **Per-Directory Caching** (automatic):
  - Each transcript directory gets unique cache file based on MD5 hash of absolute path
  - Example: `~/.transcript_search_cache_8d6ace94cf06.json`
  - Switch between directories seamlessly - separate caches maintained automatically
  - Cache file name shown in GUI on startup: `📁 Cache: .transcript_search_cache_xxxxx.json`
  - Override with `--store-file` flag for custom cache locations
- **Key Differences from Original GUI**:
  - No context caching (File Search handles indexing)
  - No conversation history (stateless queries)
  - Automatic citations from grounding metadata
  - Persistent storage in File Search stores vs. temporary file uploads

### enrich_transcripts.py
Speaker identification enrichment using Gemini 2.5 LLM:
- `SpeakerIdentifier`: Main class for analyzing and identifying speakers
  - `__init__()`: Initializes Gemini 2.5 Flash client
  - `analyze_speakers()`: Analyzes transcript to identify speakers
    - Examines first 8000 characters (token limit optimization)
    - Looks for: self-introductions, how speakers address each other, roles/companies
    - Returns JSON with speaker mappings, confidence levels, and evidence
    - Provides podcast format detection (interview, panel, solo, conversation)
  - `enrich_transcript()`: Adds identified names to transcript
    - Format: `[John Smith]: dialogue` (original speaker labels removed)
    - Unknown speakers keep original labels: `[Speaker A]: dialogue`
    - Includes speaker identification summary header
    - Shows confidence levels and evidence for each identification
- `process_single_transcript()`: Thread-safe single file processing
  - Reads original transcript with speaker labels
  - Analyzes conversation context to identify real names
  - Saves enriched transcript to output directory
  - Saves JSON analysis file with detailed findings
- `find_transcript_files()`: Flexible file discovery
  - Supports single file, directory, episode number, or pattern matching
  - Automatically filters for .txt files
  - Episode number matching: "001_Episode.txt" or "1_Episode.txt"
- **Concurrent Processing**:
  - Uses `ThreadPoolExecutor` for parallel speaker analysis
  - Default: 10 concurrent workers for faster processing
  - Configurable with `--concurrent N` flag (use `--concurrent 1` for sequential)
  - Thread-safe printing with locks
- **Resume Functionality**:
  - Automatically skips files that have already been enriched
  - Checks for both full and shortened filename variations
  - Handles interrupted processing gracefully
  - Use `--force` flag to re-process existing files
- **Output Format**:
  - Enriched transcript: Original file with speaker identifications
  - Analysis JSON: Detailed findings with confidence scores and evidence
  - Output directory behavior:
    - When input is a directory: `{input_dir}-with_id/` (e.g., `transcripts-with_id/`)
    - When input is a file: `speaker_id/`
    - Can be overridden with `--output-dir` flag
- **Key Features**:
  - Does NOT trust transcription software speaker labels
  - Analyzes actual conversation content for clues
  - Provides confidence levels (high/medium/low) for each identification
  - Shows evidence snippets supporting each identification
  - Handles unknown speakers gracefully (keeps original labels)
  - Automatic long filename handling (truncates to filesystem limits)
  - Smart resume: skips already-processed files (checks full and shortened names)

### download_episodes.py
Main download script with date filtering:
- `sanitize_filename()`: Cleans episode titles for safe filesystem use
- `download_file()`: Handles HTTP streaming download with browser headers to avoid 403 errors
- `filter_episodes_by_date()`: Filters episodes by publication date (start/end range)
- `main()`: Orchestrates RSS parsing, date filtering, and episode downloads
- **Date filtering options**:
  - Default: Last 6 months
  - `--last N --unit [days|months|years]`: Relative time period
  - `--date-range START END`: Specific date range (YYYY-MM-DD)
  - `--all`: No date filtering (download all episodes)

### transcribe_episodes.py
Transcription script with speaker diarization:
- `AssemblyAITranscriber`: Class handling API interactions
  - `upload_file()`: Uploads audio to AssemblyAI
  - `request_transcription()`: Initiates transcription with speaker labels enabled
  - `wait_for_transcription()`: Polls for completion
- `format_transcript_with_speakers()`: Formats output with speaker labels
- `save_transcription()`: Saves in TXT, JSON, and SRT formats
- `create_srt_file()`: Generates subtitle files from word-level timestamps

## Key Implementation Details

### Download Script
- Uses `feedparser` to parse RSS/XML feed structure
- **Date filtering** (default: last 6 months):
  - Parses publication dates from RSS feed (`published_parsed`, `published`, `updated_parsed`, `updated`)
  - Supports relative periods (last N days/months/years) or specific date ranges
  - Episodes without publication dates are skipped during filtering
- Browser-like HTTP headers (User-Agent, Referer) to prevent 403 Forbidden errors
- Files numbered sequentially (001, 002, etc.) with sanitized episode titles
- Skips already-downloaded files to support resuming
- 1-second delay between downloads (sequential mode)
- Removes partial files if download fails
- Concurrent downloads supported (default: 5 threads)

### Transcription Script
- Uses AssemblyAI REST API with speaker diarization (`speaker_labels: True`)
- Auto-detects number of speakers
- Outputs three formats:
  - `.txt`: Human-readable with speaker labels
  - `.json`: Full API response including word-level timestamps and confidence scores
  - `.srt`: Standard subtitle format for video players (optional with `--skip-srt`)
- **Concurrent processing**:
  - `process_single_episode()`: Thread-safe episode processing function
  - Uses `ThreadPoolExecutor` for parallel uploads and transcriptions
  - Default: 5 concurrent episodes, configurable with `--concurrent`
  - Thread-safe stats tracking with locks
  - Automatic verbose mode control (detailed progress in sequential, simplified in concurrent)
- **Robust resume functionality**:
  - `is_transcription_complete()`: Checks for all required files (TXT, JSON, SRT)
  - Verifies files are not empty
  - Automatically resumes after interruptions
  - `--force` flag to override and re-transcribe
  - Smart deduplication: Recognizes both original and audio-only versions as same episode
- **Audio extraction (enabled by default)**:
  - `extract_audio_only()`: Extracts audio-only versions using pydub library
  - Creates `*_audio.mp3` files alongside originals for faster uploads
  - **Optimized for speech**: Mono channel, 22050 Hz, 64kbps MP3 encoding
  - Significant size reduction: typically 50-80% smaller than originals
  - Automatically reuses existing audio-only files
  - `get_file_for_upload()`: Prefers audio-only version if available
  - Reduces upload time and bandwidth usage (especially for video files)
  - Shows file size reduction percentage after extraction
  - Disable with `--no-extract-audio` flag
  - Requires: `pip install pydub` (gracefully falls back if not installed)
- **Detailed progress indication** (works in both sequential and concurrent modes):
  - Upload: Milestone-based progress (25%, 50%, 75%, 100%) with timing
  - Transcription: Status updates every 30s (queued/processing) with elapsed time
  - Episode labels for easy tracking in concurrent mode (e.g., `[3/25]`)
  - Thread-safe printing prevents garbled output
  - File size display for upload planning
- Progress tracking with summary statistics (transcribed, skipped, failed)
- Polling-based async processing (checks every 5 seconds)

### Speaker Identification Enrichment Script
- Uses Gemini 2.5 Flash LLM to analyze conversation context
- **Independent analysis**: Does NOT trust speaker labels from transcription software
- **Context-based identification**:
  - Analyzes how speakers introduce themselves ("I'm John Smith, CEO of...")
  - Looks for how others address them ("Thanks for having me, Sarah")
  - Identifies roles and companies mentioned ("As the founder of X...")
  - Detects host vs guest dynamics
- **Analysis process**:
  - Reads first 8000 characters of transcript for analysis
  - Sends to Gemini with structured JSON prompt
  - Receives speaker mappings with confidence levels and evidence
  - Temperature: 0.1 for factual, consistent analysis
- **Output format**:
  - Enriched transcript with format: `[Speaker A → John Smith]: dialogue`
  - Header section showing all identifications with confidence and evidence
  - Separate JSON file with complete analysis details
- **Confidence levels**:
  - High: Strong evidence (direct introduction, multiple references)
  - Medium: Reasonable inference from context
  - Low: Weak or ambiguous clues
  - Unknown: No identification possible (keeps original label)
- **Concurrent processing**:
  - Thread-safe processing with locks for console output
  - Each episode analyzed independently in parallel
  - Progress tracking shows identified names as they complete
- **File matching**:
  - Episode number: "5" matches "001_Episode.txt" through "005_Episode.txt"
  - Pattern: "interview" matches any filename containing "interview"
  - Supports both specific files and directory-wide processing

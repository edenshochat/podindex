# Belt and Road Download

Python scripts to download podcast episodes from an RSS feed and transcribe them with speaker identification.

## Quick Start

### 1. Download Episodes

```bash
# Install dependencies
pip install -r requirements.txt

# Download all episodes
python download_episodes.py
```

Episodes will be saved in the `episodes/` directory.

### 2. Transcribe Episodes (Optional)

```bash
# Get a free API key from https://www.assemblyai.com/dashboard/signup
export ASSEMBLYAI_API_KEY="your-api-key-here"

# Transcribe all downloaded episodes
python transcribe_episodes.py

# Or transcribe a single episode
python transcribe_episodes.py 1                    # By episode number
python transcribe_episodes.py "001_Episode.mp3"    # By filename
python transcribe_episodes.py "durian"             # By partial name match

# Force re-transcription (even if already transcribed)
python transcribe_episodes.py --force

# Skip generating SRT files to save time
python transcribe_episodes.py --skip-srt

# Process 10 episodes concurrently (default: 5)
python transcribe_episodes.py --concurrent 10
```

**Resume Support**: The script automatically skips already-transcribed episodes, making it safe to restart after interruptions. It checks for complete transcription (TXT, JSON, and SRT files) before skipping.

Transcripts will be saved in the `transcripts/` directory in multiple formats:
- `.txt` - Formatted transcript with speaker labels
- `.json` - Full API response with metadata
- `.srt` - Subtitle file with timestamps

### 3. Search Transcripts (Optional)

```bash
# Get a free API key from https://makersuite.google.com/app/apikey
export GOOGLE_API_KEY="your-api-key-here"

# Start interactive search
python search_transcripts.py
```

Interactive commands:
- Ask any question about the podcast content
- Type `list` to show all episodes
- Type `stats` to show statistics
- Type `quit` to exit

## Features

### Download Script
- Downloads all episodes from the RSS feed
- Shows progress for each download
- Skips already-downloaded episodes (resumable)
- Sanitizes filenames for compatibility
- Sequential numbering for easy organization

### Transcription Script
- **Speaker diarization** - Automatically identifies and labels different speakers
- Multiple output formats (TXT, JSON, SRT)
- **Concurrent processing** - Process up to 5 episodes simultaneously (configurable with `--concurrent`)
- **Automatic resume** - Skips already-transcribed episodes (checks all output files)
- **Force mode** - Re-transcribe even if files exist (`--force`)
- **Skip SRT** - Save time by not generating subtitles (`--skip-srt`)
- **Real-time progress** - Upload milestones (25/50/75/100%), transcription status updates, elapsed time (works in concurrent mode!)
- Progress tracking and summary statistics
- Uses AssemblyAI API (~$0.65/hour of audio)
- Automatic upload and processing

### Search Script
- **AI-powered search** - Ask questions in natural language using Google Gemini 2.5 Flash
- **Context caching** - First startup caches all transcripts, subsequent queries are instant (1 hour cache, files persist for reuse)
- **Code execution** - Advanced analysis using Gemini's built-in Python code execution
- **Contextual answers** - Gemini reads all transcripts and provides detailed answers
- **Speaker attribution** - Answers include who said what
- **Episode references** - Shows which episodes contain relevant information
- **Pattern analysis** - Can identify themes and patterns across episodes
- Interactive CLI with episode listing and statistics
- Automatic file upload and cleanup

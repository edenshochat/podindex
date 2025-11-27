#!/usr/bin/env python3
"""
Transcribe podcast episodes using AssemblyAI with speaker diarization.
"""

import argparse
import os
import sys
import time
import json
import traceback
import socket
import ssl
from pathlib import Path
from datetime import datetime
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from dotenv import load_dotenv

try:
    from pydub import AudioSegment
    PYDUB_AVAILABLE = True
except ImportError:
    PYDUB_AVAILABLE = False


def get_audio_only_path(original_path):
    """
    Get the path for the audio-only version of a file.
    Always uses .mp3 extension for optimized compression.
    """
    path = Path(original_path)
    stem = path.stem
    # Don't add _audio if it already has it
    if stem.endswith('_audio'):
        return path.with_suffix('.mp3')
    return path.parent / f'{stem}_audio.mp3'


def get_base_episode_name(filepath):
    """Get base episode name without _audio suffix for consistent transcription naming."""
    stem = Path(filepath).stem
    if stem.endswith('_audio'):
        return stem[:-6]  # Remove '_audio' suffix
    return stem


def extract_audio_only(input_path, output_path=None, episode_label=""):
    """
    Extract audio-only version of media file using pydub.

    Args:
        input_path: Path to input media file
        output_path: Optional path for output (defaults to input_path with _audio suffix)
        episode_label: Optional label for progress messages

    Returns:
        Path to extracted audio file, or None if extraction failed
    """
    if not PYDUB_AVAILABLE:
        print(f'{episode_label}  Warning: pydub not available, skipping audio extraction')
        print(f'{episode_label}  Install with: pip install pydub')
        return None

    input_path = Path(input_path)
    if output_path is None:
        output_path = get_audio_only_path(input_path)
    else:
        output_path = Path(output_path)

    # Skip if output already exists
    if output_path.exists():
        return output_path

    try:
        print(f'{episode_label}  Extracting audio-only version...')
        start_time = time.time()

        # Load the audio/video file
        audio = AudioSegment.from_file(str(input_path))

        # Optimize for speech/podcast to maximize file size reduction:
        # - Mono channel (most podcasts are mono, halves the data)
        # - 22050 Hz sample rate (sufficient for speech, half of CD quality)
        # - 64kbps bitrate (excellent quality for speech)
        audio = audio.set_channels(1)  # Convert to mono
        audio = audio.set_frame_rate(22050)  # Optimize sample rate for speech

        # Always export as MP3 with optimized settings for maximum compression
        # Force output to be .mp3 regardless of input format
        output_path_mp3 = output_path.with_suffix('.mp3')

        audio.export(
            str(output_path_mp3),
            format="mp3",
            bitrate="64k",  # 64kbps is excellent for speech, aggressive compression
            parameters=["-ac", "1", "-ar", "22050"]  # Force mono and sample rate
        )

        elapsed = time.time() - start_time
        input_size = input_path.stat().st_size / (1024 * 1024)
        output_size = output_path_mp3.stat().st_size / (1024 * 1024)
        reduction = ((input_size - output_size) / input_size * 100) if input_size > 0 else 0

        print(f'{episode_label}  ✓ Audio extracted in {elapsed:.1f}s ({input_size:.1f} MB → {output_size:.1f} MB, {reduction:.1f}% reduction)')
        return output_path_mp3

    except Exception as e:
        print(f'{episode_label}  ⚠ Audio extraction failed: {e}')
        print(f'{episode_label}  Will use original file for upload')
        return None


def get_file_for_upload(episode_file, extract_audio=True, episode_label=""):
    """
    Get the best file to use for upload (prefer audio-only if available).

    Args:
        episode_file: Original episode file path
        extract_audio: Whether to extract audio if not already done
        episode_label: Optional label for progress messages

    Returns:
        Path to file to upload (either audio-only or original)
    """
    episode_file = Path(episode_file)
    audio_only_path = get_audio_only_path(episode_file)

    # If audio-only already exists, use it
    if audio_only_path.exists():
        return audio_only_path

    # If extraction is disabled or not available, use original
    if not extract_audio or not PYDUB_AVAILABLE:
        return episode_file

    # Try to extract audio-only
    extracted = extract_audio_only(episode_file, audio_only_path, episode_label)
    if extracted:
        return extracted

    # Fall back to original if extraction failed
    return episode_file


class AssemblyAITranscriber:
    """Handle transcription using AssemblyAI API."""

    def __init__(self, api_key, verbose=True, print_lock=None):
        self.api_key = api_key
        self.base_url = 'https://api.assemblyai.com/v2'
        self.headers = {'authorization': api_key}
        self.verbose = verbose  # Control detailed progress output
        self.print_lock = print_lock  # Thread-safe printing

        # Create requests session with retry logic
        self.session = self._create_session_with_retries()

    def _create_session_with_retries(self):
        """Create a requests session with automatic retry logic for transient errors."""
        session = requests.Session()

        # Configure retry strategy
        retry_strategy = Retry(
            total=5,  # Total number of retries
            backoff_factor=2,  # Wait 1s, 2s, 4s, 8s, 16s between retries
            status_forcelist=[429, 500, 502, 503, 504],  # Retry on these HTTP status codes
            allowed_methods=["HEAD", "GET", "PUT", "DELETE", "OPTIONS", "TRACE", "POST"],  # Include POST
            raise_on_status=False  # Don't raise exception on failed retries (we'll handle it)
        )

        # Mount retry adapter for both HTTP and HTTPS
        adapter = HTTPAdapter(max_retries=retry_strategy)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        return session

    def _log_ssl_debug_info(self, exception, url, attempt, episode_label):
        """Log comprehensive debug information for SSL/connection errors."""
        def safe_print(msg):
            if self.print_lock:
                with self.print_lock:
                    print(msg)
            else:
                print(msg)

        safe_print(f'\n{episode_label} ═══ SSL/CONNECTION ERROR DEBUG INFO ═══')
        safe_print(f'{episode_label} Timestamp: {datetime.now().isoformat()}')
        safe_print(f'{episode_label} Attempt: {attempt}')
        safe_print(f'{episode_label} URL: {url}')
        safe_print(f'{episode_label}')

        # Exception details
        safe_print(f'{episode_label} Exception Type: {type(exception).__name__}')
        safe_print(f'{episode_label} Exception Message: {str(exception)}')
        safe_print(f'{episode_label}')

        # SSL/TLS information
        try:
            safe_print(f'{episode_label} OpenSSL Version: {ssl.OPENSSL_VERSION}')
            safe_print(f'{episode_label} SSL Protocol Support: {ssl.PROTOCOL_TLS}')
            safe_print(f'{episode_label}')
        except Exception as e:
            safe_print(f'{episode_label} Could not get SSL info: {e}')

        # Network information
        try:
            hostname = 'api.assemblyai.com'
            ip_address = socket.gethostbyname(hostname)
            safe_print(f'{episode_label} Hostname: {hostname}')
            safe_print(f'{episode_label} Resolved IP: {ip_address}')
            safe_print(f'{episode_label}')
        except Exception as e:
            safe_print(f'{episode_label} Could not resolve hostname: {e}')

        # Connection test
        try:
            safe_print(f'{episode_label} Testing TCP connection...')
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(5)
            result = sock.connect_ex(('api.assemblyai.com', 443))
            sock.close()
            if result == 0:
                safe_print(f'{episode_label} TCP connection: SUCCESS (port 443 is open)')
            else:
                safe_print(f'{episode_label} TCP connection: FAILED (error code: {result})')
            safe_print(f'{episode_label}')
        except Exception as e:
            safe_print(f'{episode_label} Connection test failed: {e}')

        # Full traceback
        safe_print(f'{episode_label} Full Traceback:')
        tb_lines = traceback.format_exception(type(exception), exception, exception.__traceback__)
        for line in tb_lines:
            for subline in line.rstrip().split('\n'):
                safe_print(f'{episode_label}   {subline}')

        safe_print(f'{episode_label} ═══════════════════════════════════════\n')

    def upload_file(self, filepath, episode_label=""):
        """Upload audio file to AssemblyAI and return the URL with progress indication."""
        file_size = filepath.stat().st_size
        file_size_mb = file_size / (1024 * 1024)

        def safe_print(msg):
            """Thread-safe print with optional lock."""
            if self.print_lock:
                with self.print_lock:
                    print(msg)
            else:
                print(msg)

        # Always show upload start (even in concurrent mode)
        safe_print(f'{episode_label}  Uploading ({file_size_mb:.1f} MB)...')

        upload_url = f'{self.base_url}/upload'
        start_time = time.time()

        # Adaptive retry strategy based on file size
        # Larger files get more retries since they're more likely to encounter network issues
        if file_size_mb < 10:
            max_attempts = 3
        elif file_size_mb < 50:
            max_attempts = 5
        else:
            max_attempts = 7

        safe_print(f'{episode_label}  Upload retry limit: {max_attempts} attempts for {file_size_mb:.1f} MB file')

        for attempt in range(max_attempts):
            # Milestone-based progress (reset for each attempt)
            milestones = [25, 50, 75, 100]
            last_milestone = 0
            uploaded_bytes = 0
            last_progress_time = time.time()

            # Adaptive chunk size based on file size
            # Larger chunks = fewer write operations = less chance of timeout
            if file_size_mb < 10:
                chunk_size = 65536  # 64 KB for small files
            elif file_size_mb < 50:
                chunk_size = 131072  # 128 KB for medium files
            else:
                chunk_size = 262144  # 256 KB for large files

            def file_reader(file_obj):
                """Generator that yields chunks and tracks progress."""
                nonlocal last_milestone, uploaded_bytes, last_progress_time
                uploaded_bytes = 0
                while True:
                    chunk = file_obj.read(chunk_size)
                    if not chunk:
                        break
                    uploaded_bytes += len(chunk)
                    percent = (uploaded_bytes / file_size) * 100

                    # Show milestones (thread-safe)
                    for milestone in milestones:
                        if percent >= milestone and last_milestone < milestone:
                            elapsed_since_start = time.time() - start_time
                            safe_print(f'{episode_label}  Upload: {milestone}% ({uploaded_bytes / (1024*1024):.1f} MB) - {elapsed_since_start:.0f}s elapsed')
                            last_milestone = milestone
                            last_progress_time = time.time()
                            break

                    yield chunk

            if attempt > 0:
                safe_print(f'{episode_label}  Attempt {attempt + 1}/{max_attempts}: Starting upload...')

            try:
                with open(filepath, 'rb') as f:
                    # Increase timeouts significantly for large files
                    # Connect: 60s, Read: 600s (10 min)
                    # Note: requests doesn't support write timeout directly
                    response = self.session.post(
                        upload_url,
                        headers=self.headers,
                        data=file_reader(f),
                        timeout=(60, 600)
                    )

                response.raise_for_status()
                upload_url = response.json()['upload_url']

                elapsed = time.time() - start_time
                safe_print(f'{episode_label}  ✓ Uploaded in {elapsed:.1f}s')
                return upload_url

            except (requests.exceptions.SSLError, requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout, requests.exceptions.RequestException) as e:
                # Determine error type for better messaging
                error_type = type(e).__name__
                is_timeout = 'timeout' in str(e).lower() or isinstance(e, requests.exceptions.Timeout)

                # Show progress made before failure
                if uploaded_bytes > 0:
                    progress_pct = (uploaded_bytes / file_size) * 100
                    safe_print(f'{episode_label}  Upload progress before failure: {progress_pct:.1f}% ({uploaded_bytes / (1024*1024):.1f} MB)')

                # Log detailed debug information
                self._log_ssl_debug_info(e, upload_url, attempt + 1, episode_label)

                if attempt < max_attempts - 1:
                    # Longer backoff for timeout errors (network might be congested)
                    if is_timeout:
                        wait_time = 2 ** (attempt + 1)  # 2s, 4s, 8s, 16s...
                        safe_print(f'{episode_label}  ⚠ Upload timed out after {uploaded_bytes / (1024*1024):.1f} MB, retrying in {wait_time}s... (attempt {attempt + 1}/{max_attempts})')
                    else:
                        wait_time = 2 ** attempt  # 1s, 2s, 4s...
                        safe_print(f'{episode_label}  ⚠ Upload failed ({error_type}), retrying in {wait_time}s... (attempt {attempt + 1}/{max_attempts})')

                    time.sleep(wait_time)
                else:
                    safe_print(f'{episode_label}  ✗ Upload failed after {max_attempts} attempts')
                    safe_print(f'{episode_label}  Final error: {error_type}: {str(e)}')
                    if is_timeout:
                        safe_print(f'{episode_label}  Suggestion: Check network connection or try during off-peak hours')
                    raise

    def request_transcription(self, audio_url, episode_label=""):
        """Submit transcription request with speaker diarization."""
        def safe_print(msg):
            """Thread-safe print with optional lock."""
            if self.print_lock:
                with self.print_lock:
                    print(msg)
            else:
                print(msg)

        safe_print(f'{episode_label}  Requesting transcription...')

        transcript_request = {
            'audio_url': audio_url,
            'speaker_labels': True,  # Enable speaker diarization
            'speakers_expected': None,  # Auto-detect number of speakers
        }

        try:
            response = self.session.post(
                f'{self.base_url}/transcript',
                headers=self.headers,
                json=transcript_request,
                timeout=30
            )
            response.raise_for_status()

            transcript_id = response.json()['id']
            safe_print(f'{episode_label}  ✓ Transcription requested')
            return transcript_id

        except (requests.exceptions.SSLError, requests.exceptions.ConnectionError,
                requests.exceptions.Timeout, requests.exceptions.RequestException) as e:
            safe_print(f'{episode_label}  ✗ Transcription request failed: {type(e).__name__}: {str(e)}')
            self._log_ssl_debug_info(e, f'{self.base_url}/transcript', 1, episode_label)
            raise

    def wait_for_transcription(self, transcript_id, audio_duration=None, episode_label=""):
        """Poll for transcription completion with progress indication."""
        def safe_print(msg):
            """Thread-safe print with optional lock."""
            if self.print_lock:
                with self.print_lock:
                    print(msg)
            else:
                print(msg)

        polling_url = f'{self.base_url}/transcript/{transcript_id}'
        start_time = time.time()
        last_status = None
        last_update_time = start_time

        while True:
            try:
                response = self.session.get(polling_url, headers=self.headers, timeout=30)
                response.raise_for_status()

                result = response.json()
                status = result['status']
                elapsed = time.time() - start_time
            except (requests.exceptions.SSLError, requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout, requests.exceptions.RequestException) as e:
                safe_print(f'{episode_label}  ⚠ Polling failed ({type(e).__name__}), retrying in 10s...')
                self._log_ssl_debug_info(e, polling_url, 1, episode_label)
                time.sleep(10)
                continue

            if status == 'completed':
                safe_print(f'{episode_label}  ✓ Transcription completed in {elapsed:.0f}s')
                return result
            elif status == 'error':
                error_msg = result.get('error', 'Unknown error')
                raise Exception(f'Transcription failed: {error_msg}')
            else:
                # Show status updates every 30 seconds or on status change
                if status != last_status or (time.time() - last_update_time) >= 30:
                    status_display = {
                        'queued': 'Queued',
                        'processing': 'Processing',
                    }.get(status, status.capitalize())

                    safe_print(f'{episode_label}  Status: {status_display} (elapsed: {elapsed:.0f}s)')
                    last_status = status
                    last_update_time = time.time()

                time.sleep(5)

    def transcribe_file(self, filepath, episode_label=""):
        """Full transcription workflow for a single file."""
        # Upload file
        audio_url = self.upload_file(filepath, episode_label=episode_label)

        # Request transcription
        transcript_id = self.request_transcription(audio_url, episode_label=episode_label)

        # Get audio duration for progress estimation (if available from previous transcription)
        # For now, we'll estimate based on file size: ~1 minute per MB for typical audio
        file_size_mb = filepath.stat().st_size / (1024 * 1024)
        estimated_duration = file_size_mb * 60  # Rough estimate in seconds

        # Wait for completion
        result = self.wait_for_transcription(transcript_id, audio_duration=estimated_duration, episode_label=episode_label)

        return result


def format_transcript_with_speakers(result):
    """Format transcript with speaker labels in a readable way."""
    lines = []

    # Add metadata
    lines.append('=' * 80)
    lines.append('TRANSCRIPT WITH SPEAKER DIARIZATION')
    lines.append('=' * 80)
    lines.append('')

    # Process utterances (segments with speaker labels)
    if 'utterances' in result and result['utterances']:
        current_speaker = None

        for utterance in result['utterances']:
            speaker = utterance['speaker']
            text = utterance['text']

            # Add spacing between different speakers
            if speaker != current_speaker:
                if current_speaker is not None:
                    lines.append('')
                lines.append(f'[Speaker {speaker}]:')
                current_speaker = speaker

            lines.append(f'{text}')

    else:
        # Fallback to plain transcript if no speaker data
        lines.append('[No speaker diarization available]')
        lines.append('')
        lines.append(result.get('text', 'No transcript text available'))

    lines.append('')
    lines.append('=' * 80)

    return '\n'.join(lines)


def save_transcription(result, episode_file, transcripts_dir, skip_srt=False):
    """
    Save transcription in multiple formats using base episode name.

    Args:
        result: Transcription result from AssemblyAI
        episode_file: Path to the episode file (original or audio-only)
        transcripts_dir: Directory to save transcriptions
        skip_srt: Whether to skip SRT file generation
    """
    # Use base name without _audio suffix for consistent naming
    base_name = get_base_episode_name(episode_file)
    base_path = transcripts_dir / base_name

    # Save formatted transcript with speakers
    txt_path = base_path.with_suffix('.txt')
    with open(txt_path, 'w', encoding='utf-8') as f:
        f.write(format_transcript_with_speakers(result))
    print(f'  Saved formatted transcript: {txt_path.name}')

    # Save full JSON result
    json_path = base_path.with_suffix('.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f'  Saved full JSON: {json_path.name}')

    # Save SRT subtitle format if available and not skipped
    if not skip_srt and 'words' in result and result['words']:
        srt_path = base_path.with_suffix('.srt')
        create_srt_file(result['words'], srt_path)
        print(f'  Saved SRT subtitles: {srt_path.name}')


def create_srt_file(words, output_path):
    """Create SRT subtitle file from word-level timestamps."""
    lines = []
    subtitle_num = 1

    # Group words into subtitle chunks (roughly 10 words or 5 seconds)
    chunk_size = 10
    for i in range(0, len(words), chunk_size):
        chunk = words[i:i + chunk_size]
        if not chunk:
            continue

        start_ms = chunk[0]['start']
        end_ms = chunk[-1]['end']
        text = ' '.join(word['text'] for word in chunk)

        # Format timestamps for SRT (HH:MM:SS,mmm)
        start_time = format_srt_timestamp(start_ms)
        end_time = format_srt_timestamp(end_ms)

        lines.append(str(subtitle_num))
        lines.append(f'{start_time} --> {end_time}')
        lines.append(text)
        lines.append('')

        subtitle_num += 1

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))


def format_srt_timestamp(milliseconds):
    """Convert milliseconds to SRT timestamp format."""
    seconds, ms = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{int(hours):02d}:{int(minutes):02d}:{int(seconds):02d},{int(ms):03d}'


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description='Transcribe podcast episodes with speaker diarization using AssemblyAI.'
    )
    parser.add_argument(
        'episode',
        nargs='?',
        help='Specific episode to transcribe (filename, episode number, or path). If not provided, all episodes will be transcribed.'
    )
    parser.add_argument(
        '--force',
        '-f',
        action='store_true',
        help='Force re-transcription even if transcript files already exist'
    )
    parser.add_argument(
        '--skip-srt',
        action='store_true',
        help='Skip generating SRT subtitle files'
    )
    parser.add_argument(
        '--concurrent',
        '-c',
        type=int,
        default=5,
        metavar='N',
        help='Number of concurrent transcriptions (default: 5)'
    )
    parser.add_argument(
        '--output-dir',
        '-o',
        type=str,
        default='transcriptions',
        metavar='DIR',
        help='Output directory for transcription files (default: transcriptions)'
    )
    parser.add_argument(
        '--extract-audio',
        action='store_true',
        default=True,
        help='Extract audio-only version before upload to reduce file size (default: True)'
    )
    parser.add_argument(
        '--no-extract-audio',
        dest='extract_audio',
        action='store_false',
        help='Skip audio extraction and upload original files'
    )
    return parser.parse_args()


def is_transcription_complete(audio_file, transcripts_dir, check_srt=True):
    """
    Check if transcription files exist for the given audio file.
    Handles both original and audio-only versions (deduplication).
    """
    # Get base name without _audio suffix for consistent checking
    base_name = get_base_episode_name(audio_file)

    # Try to find transcription with base name
    base_path = transcripts_dir / base_name

    txt_path = base_path.with_suffix('.txt')
    json_path = base_path.with_suffix('.json')
    srt_path = base_path.with_suffix('.srt')

    # Check required files (txt and json)
    if not txt_path.exists() or not json_path.exists():
        return False

    # Check SRT file if requested
    if check_srt and not srt_path.exists():
        return False

    # Verify files are not empty
    if txt_path.stat().st_size == 0 or json_path.stat().st_size == 0:
        return False

    return True


def _print_progress_update(stats, total, start_time, print_lock):
    """Print comprehensive progress update with bar, percentage, and ETA."""
    completed = stats['transcribed'] + stats['skipped'] + stats['failed']

    if completed == 0:
        return

    # Calculate percentage
    percent = (completed / total) * 100

    # Create progress bar (40 characters wide)
    bar_width = 40
    filled = int(bar_width * completed / total)
    bar = '█' * filled + '░' * (bar_width - filled)

    # Calculate ETA based on average time per episode
    elapsed = time.time() - start_time
    avg_time_per_episode = elapsed / completed
    remaining_episodes = total - completed
    eta_seconds = avg_time_per_episode * remaining_episodes

    # Format ETA
    if eta_seconds < 60:
        eta_str = f'{eta_seconds:.0f}s'
    elif eta_seconds < 3600:
        eta_str = f'{eta_seconds/60:.0f}m'
    else:
        hours = eta_seconds / 3600
        minutes = (eta_seconds % 3600) / 60
        eta_str = f'{hours:.0f}h {minutes:.0f}m'

    # Print consolidated progress (assumes lock is already held by caller)
    print(f'  Progress: [{bar}] {percent:.0f}% ({completed}/{total})')
    if remaining_episodes > 0:
        print(f'  ETA: ~{eta_str} remaining | Avg: {avg_time_per_episode/60:.1f} min/episode')
    print()


def process_single_episode(audio_file, idx, total, transcriber, transcripts_dir, args, stats, stats_lock, print_lock, start_time):
    """Process a single episode (for concurrent execution)."""
    episode_label = f'[{idx}/{total}]'
    episode_start_time = time.time()

    with print_lock:
        print(f'{episode_label} Processing: {audio_file.name}')

    # Check if already transcribed (unless force mode)
    if not args.force and is_transcription_complete(audio_file, transcripts_dir, check_srt=not args.skip_srt):
        with print_lock:
            print(f'{episode_label} ✓ Already transcribed. Skipping.')
        with stats_lock:
            stats['skipped'] += 1
            _print_progress_update(stats, total, start_time, print_lock)
        return {'status': 'skipped', 'file': audio_file.name}

    try:
        # Get the file to upload (prefer audio-only if extraction enabled)
        upload_file = get_file_for_upload(audio_file, extract_audio=args.extract_audio, episode_label=episode_label)

        with print_lock:
            if upload_file != audio_file:
                print(f'{episode_label} Using audio-only: {upload_file.name}')

        # Transcribe with episode label for progress updates
        result = transcriber.transcribe_file(upload_file, episode_label=episode_label)

        # Save results using base episode name (without _audio suffix)
        save_transcription(result, audio_file, transcripts_dir, skip_srt=args.skip_srt)

        episode_elapsed = time.time() - episode_start_time
        with print_lock:
            print(f'{episode_label} ✓ Transcription complete! (took {episode_elapsed/60:.1f} min)')
        with stats_lock:
            stats['transcribed'] += 1
            _print_progress_update(stats, total, start_time, print_lock)

        return {'status': 'success', 'file': audio_file.name}

    except Exception as e:
        with print_lock:
            print(f'{episode_label} ✗ Error: {e}')
        with stats_lock:
            stats['failed'] += 1
            _print_progress_update(stats, total, start_time, print_lock)

        return {'status': 'failed', 'file': audio_file.name, 'error': str(e)}


def find_episode_file(episode_arg, audio_files):
    """Find the specific episode file based on user input."""
    if not episode_arg:
        return None

    # Try as direct path first
    episode_path = Path(episode_arg)
    if episode_path.exists() and episode_path.is_file():
        return episode_path

    # Try to match by filename
    for audio_file in audio_files:
        if audio_file.name == episode_arg:
            return audio_file

    # Try to match by episode number (e.g., "1", "001", "12")
    episode_num = episode_arg.strip().zfill(3)  # Pad to 3 digits
    for audio_file in audio_files:
        if audio_file.name.startswith(episode_num + '_'):
            return audio_file

    # Try partial filename match
    episode_lower = episode_arg.lower()
    for audio_file in audio_files:
        if episode_lower in audio_file.name.lower():
            return audio_file

    return None


def log_system_info():
    """Log system and environment information for debugging."""
    print('\n═══ SYSTEM ENVIRONMENT INFO ═══')
    print(f'Python Version: {sys.version}')
    print(f'Platform: {sys.platform}')

    try:
        import platform
        print(f'OS: {platform.system()} {platform.release()}')
        print(f'Machine: {platform.machine()}')
    except:
        pass

    print(f'OpenSSL Version: {ssl.OPENSSL_VERSION}')

    try:
        import certifi
        print(f'Certifi Version: {certifi.__version__}')
        print(f'Certifi Path: {certifi.where()}')
    except ImportError:
        print('Certifi: Not installed')

    print(f'Requests Version: {requests.__version__}')

    try:
        import urllib3
        print(f'urllib3 Version: {urllib3.__version__}')
    except:
        pass

    # Audio extraction library
    if PYDUB_AVAILABLE:
        print('pydub: Available (audio extraction enabled)')
    else:
        print('pydub: Not installed (install with: pip install pydub)')

    print('═══════════════════════════════\n')


def main():
    # Parse command line arguments
    args = parse_args()

    # Log system information for debugging
    log_system_info()

    # Load environment variables from .env file
    load_dotenv()

    # Get API key from environment variable
    api_key = os.getenv('ASSEMBLYAI_API_KEY')

    if not api_key:
        print('Error: ASSEMBLYAI_API_KEY environment variable not set.')
        print('\nTo set it:')
        print('  export ASSEMBLYAI_API_KEY="your-api-key-here"')
        print('\nGet your API key at: https://www.assemblyai.com/dashboard/signup')
        sys.exit(1)

    # Setup paths
    episodes_dir = Path('episodes')
    transcripts_dir = Path(args.output_dir)
    transcripts_dir.mkdir(exist_ok=True)

    if not episodes_dir.exists():
        print(f'Error: {episodes_dir} directory not found.')
        print('Please run download_episodes.py first.')
        sys.exit(1)

    # Find all audio files
    audio_extensions = {'.mp3', '.m4a', '.wav', '.flac', '.ogg'}
    audio_files = sorted([
        f for f in episodes_dir.iterdir()
        if f.suffix.lower() in audio_extensions
    ])

    if not audio_files:
        print(f'No audio files found in {episodes_dir}')
        sys.exit(1)

    # Filter for specific episode if requested
    if args.episode:
        specific_file = find_episode_file(args.episode, audio_files)
        if not specific_file:
            print(f'Error: Could not find episode matching "{args.episode}"')
            print('\nAvailable episodes:')
            for idx, f in enumerate(audio_files, 1):
                print(f'  {idx:3d}. {f.name}')
            sys.exit(1)
        audio_files = [specific_file]
        print(f'Transcribing single episode: {specific_file.name}\n')
    else:
        print(f'Found {len(audio_files)} audio file(s) to transcribe.')
        if args.force:
            print('Force mode enabled: Will re-transcribe all episodes.')
        else:
            print('Resume mode: Will skip already-transcribed episodes.')

        # Show audio extraction info
        if args.extract_audio:
            if PYDUB_AVAILABLE:
                print('Audio extraction: ENABLED (will extract audio-only versions for faster upload)')
            else:
                print('Audio extraction: REQUESTED but pydub not available (install with: pip install pydub)')
        else:
            print('Audio extraction: DISABLED (will upload original files)')

        # Show concurrency info
        concurrent_count = min(args.concurrent, len(audio_files))
        if concurrent_count > 1:
            print(f'Concurrent processing: {concurrent_count} episodes at a time.\n')
        else:
            print('Sequential processing.\n')

    # Initialize thread-safe locks first
    stats_lock = threading.Lock()
    print_lock = threading.Lock()

    # Initialize transcriber with print lock for thread-safe output
    transcriber = AssemblyAITranscriber(api_key, verbose=True, print_lock=print_lock)

    # Track statistics (thread-safe)
    stats = {
        'total': len(audio_files),
        'skipped': 0,
        'transcribed': 0,
        'failed': 0
    }

    # Track start time for ETA calculations
    batch_start_time = time.time()

    # Process files
    if args.concurrent > 1 and len(audio_files) > 1:
        # Concurrent processing
        with ThreadPoolExecutor(max_workers=args.concurrent) as executor:
            # Submit all tasks
            future_to_file = {}
            for idx, audio_file in enumerate(audio_files, 1):
                future = executor.submit(
                    process_single_episode,
                    audio_file, idx, len(audio_files), transcriber,
                    transcripts_dir, args, stats, stats_lock, print_lock, batch_start_time
                )
                future_to_file[future] = audio_file

            # Wait for completion
            for future in as_completed(future_to_file):
                try:
                    result = future.result()
                except Exception as e:
                    with print_lock:
                        print(f'Unexpected error: {e}')
    else:
        # Sequential processing (for single episode or --concurrent 1)
        for idx, audio_file in enumerate(audio_files, 1):
            process_single_episode(
                audio_file, idx, len(audio_files), transcriber,
                transcripts_dir, args, stats, stats_lock, print_lock, batch_start_time
            )

    # Print summary
    print('=' * 60)
    print('TRANSCRIPTION SUMMARY')
    print('=' * 60)
    print(f'Total episodes:       {stats["total"]}')
    print(f'Transcribed:          {stats["transcribed"]}')
    print(f'Skipped (existing):   {stats["skipped"]}')
    print(f'Failed:               {stats["failed"]}')
    print('=' * 60)


if __name__ == '__main__':
    main()

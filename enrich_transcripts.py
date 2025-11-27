#!/usr/bin/env python3
"""
Speaker Identification Enrichment using Gemini 2.5

Analyzes podcast transcript files to identify who each speaker is based on:
- What they say about themselves
- How others refer to them
- Context clues in the conversation

Does not trust speaker labels from transcription software - performs independent analysis.

Usage:
    python enrich_transcripts.py                    # Process all transcripts/ -> transcripts-with_id/ (10 concurrent)
    python enrich_transcripts.py path/to/file.txt   # Process single file -> speaker_id/
    python enrich_transcripts.py --input-dir podcasts # Process podcasts/ -> podcasts-with_id/
    python enrich_transcripts.py --input-dir podcasts --output-dir identified # Custom output
    python enrich_transcripts.py 5                  # Process episode 5
    python enrich_transcripts.py "episode"          # Process files matching "episode"
    python enrich_transcripts.py --concurrent 1     # Sequential processing (default is 10)
    python enrich_transcripts.py --force            # Re-process existing files
"""

import os
import sys
import argparse
import logging
import json
from pathlib import Path
from typing import Dict, List, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from google import genai
from google.genai import types
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)


class SpeakerIdentifier:
    """Identifies speakers in podcast transcripts using Gemini LLM."""

    # Patterns that indicate speaker introductions
    INTRO_PATTERNS = [
        "I'm ", "I am ", "My name is ", "This is ",
        "Welcome to ", "I'm your host", "your host",
        "My guest today", "Our guest today", "Joining me today",
        "professor of", "Professor of", "CEO of", "founder of",
        "Dr. ", "Doctor "
    ]

    def __init__(self, api_key: str, model: str = 'gemini-2.5-flash'):
        """
        Initialize speaker identifier.

        Args:
            api_key: Google API key
            model: Gemini model to use (gemini-2.5-flash or gemini-2.0-flash-exp)
        """
        self.client = genai.Client(api_key=api_key)
        self.model = model
        self.episodes_context = None  # Cross-episode context from episodes.txt
        logging.info(f'Speaker identifier initialized with {model}')

    def load_episodes_context(self, episodes_file: Path) -> None:
        """
        Load cross-episode context from episodes.txt file.

        Args:
            episodes_file: Path to episodes.txt with speaker information
        """
        if not episodes_file.exists():
            logging.debug(f'No episodes.txt found at {episodes_file}')
            return

        try:
            with open(episodes_file, 'r', encoding='utf-8') as f:
                content = f.read()
            self.episodes_context = content
            logging.info(f'Loaded cross-episode context from {episodes_file}')
        except Exception as e:
            logging.warning(f'Could not load episodes context: {e}')

    def _find_intro_sections(self, transcript_text: str) -> List[str]:
        """
        Find sections of text that likely contain speaker introductions.

        Args:
            transcript_text: Full transcript text

        Returns:
            List of text sections containing potential introductions
        """
        intro_sections = []
        lines = transcript_text.split('\n')

        for i, line in enumerate(lines):
            for pattern in self.INTRO_PATTERNS:
                if pattern.lower() in line.lower():
                    # Extract context: 3 lines before and 5 lines after
                    start = max(0, i - 3)
                    end = min(len(lines), i + 6)
                    section = '\n'.join(lines[start:end])
                    if section not in intro_sections:
                        intro_sections.append(section)
                    break

        return intro_sections

    def _extract_speaker_labels(self, transcript_text: str) -> List[str]:
        """
        Extract all unique speaker labels from transcript.

        Args:
            transcript_text: Full transcript text

        Returns:
            List of speaker labels (e.g., ['Speaker A', 'Speaker B', 'Speaker C'])
        """
        import re
        pattern = r'\[([^\]]+)\]:'
        matches = re.findall(pattern, transcript_text)
        return list(dict.fromkeys(matches))  # Preserve order, remove duplicates

    def _build_analysis_text(self, transcript_text: str, max_chars: int = 15000) -> str:
        """
        Build optimized text for analysis by sampling strategically.

        Includes:
        - Beginning of transcript (first 5000 chars)
        - Sections with introduction patterns
        - Middle section sample

        Args:
            transcript_text: Full transcript text
            max_chars: Maximum characters to include

        Returns:
            Optimized analysis text
        """
        sections = []

        # 1. Always include beginning (first 5000 chars) - often has introductions
        beginning = transcript_text[:5000]
        sections.append(("BEGINNING OF TRANSCRIPT:", beginning))

        # 2. Find and include introduction sections
        intro_sections = self._find_intro_sections(transcript_text)
        for i, section in enumerate(intro_sections[:5]):  # Max 5 intro sections
            # Skip if already in beginning
            if section in beginning:
                continue
            sections.append((f"SECTION WITH INTRODUCTION PATTERN {i+1}:", section))

        # 3. Sample from middle if we have room
        total_len = sum(len(s[1]) for s in sections)
        if total_len < max_chars - 2000:
            middle_start = len(transcript_text) // 3
            middle_section = transcript_text[middle_start:middle_start + 2000]
            sections.append(("MIDDLE SECTION SAMPLE:", middle_section))

        # Build final text
        result_parts = []
        for label, content in sections:
            result_parts.append(f"\n--- {label} ---\n{content}")

        return '\n'.join(result_parts)

    def analyze_speakers(
        self,
        transcript_text: str,
        episode_title: str = "Unknown",
        retry_with_more_context: bool = True
    ) -> Dict:
        """
        Analyze transcript to identify speakers.

        Args:
            transcript_text: Full transcript text with speaker labels
            episode_title: Episode title for context
            retry_with_more_context: Whether to retry with more text if first pass fails

        Returns:
            Dict with speaker mappings and analysis
        """
        # Extract speaker labels first
        speaker_labels = self._extract_speaker_labels(transcript_text)
        logging.info(f'Found {len(speaker_labels)} speaker labels: {speaker_labels}')

        # Build optimized analysis text
        analysis_text = self._build_analysis_text(transcript_text)

        # Build cross-episode context hint
        context_hint = ""
        if self.episodes_context:
            context_hint = f"""
CROSS-EPISODE CONTEXT (speakers identified in other episodes of this podcast):
{self.episodes_context[:3000]}

Use this context to help identify recurring hosts or guests.
"""

        # Build dynamic speaker template based on actual labels found
        speaker_template = {}
        for label in speaker_labels:
            speaker_template[label] = {
                "name": "<identified name or 'Unknown'>",
                "role": "<title/role if mentioned>",
                "confidence": "<high|medium|low>",
                "evidence": ["<clue 1>", "<clue 2>"]
            }

        prompt = f"""Analyze this podcast transcript to identify who each speaker is.

Episode Title: {episode_title}
Speaker Labels Found: {', '.join(speaker_labels)}
{context_hint}
{analysis_text}

TASK: Identify each speaker by analyzing:
1. Direct introductions ("I'm [Name]", "My name is [Name]", "I'm your host [Name]")
2. How others address them ("Thanks [Name]", "Dr. [Name]")
3. Self-references to roles ("As a professor of...", "In my practice...")
4. Episode title clues (often contains guest name)
5. Podcast intro patterns ("Welcome to [Podcast Name]", "I'm [Host] and my guest today is [Guest]")

IMPORTANT:
- The episode title "{episode_title}" may contain the guest's name
- Look for patterns like "I'm [Name] and I'm a professor of [Field]"
- Look for "My guest today is [Name]" or "Welcome [Name]"
- If a speaker introduces themselves, that's HIGH confidence
- If only referenced by others, that's MEDIUM confidence
- Keep evidence brief (max 2 items, short quotes only)
- If multiple speaker labels appear to be the same person (e.g., transcription error), note this

Respond with ONLY valid JSON (no markdown, no explanation):
{{
  "podcast_format": "<interview|panel|solo|conversation>",
  "host_role": "<which speaker label is the host, e.g., 'Speaker B'>",
  "speakers": {json.dumps(speaker_template, indent=4)},
  "notes": "<any additional observations>"
}}

Replace all placeholder values with actual identified information."""

        result = self._call_llm_for_analysis(prompt, episode_title)

        # Check if analysis returned empty or mostly unknown speakers
        if retry_with_more_context and self._analysis_needs_retry(result, speaker_labels):
            logging.warning(f'First pass returned incomplete results, retrying with more context')
            # Retry with even more text
            extended_text = transcript_text[:25000] if len(transcript_text) > 25000 else transcript_text
            extended_prompt = prompt.replace(analysis_text, f"\nFULL TRANSCRIPT (first 25000 chars):\n{extended_text}")
            result = self._call_llm_for_analysis(extended_prompt, episode_title)

            if self._analysis_needs_retry(result, speaker_labels):
                logging.error(f'Second pass also returned incomplete results for: {episode_title}')

        return result

    def _analysis_needs_retry(self, result: Dict, speaker_labels: List[str]) -> bool:
        """
        Check if analysis result needs retry (too many unknowns or missing speakers).

        Args:
            result: Analysis result dict
            speaker_labels: List of expected speaker labels

        Returns:
            True if retry is needed
        """
        speakers = result.get('speakers', {})

        # No speakers identified at all
        if not speakers:
            return True

        # Count unknowns
        unknown_count = 0
        for label in speaker_labels:
            info = speakers.get(label, {})
            name = info.get('name', 'Unknown')
            if name == 'Unknown' or not name:
                unknown_count += 1

        # Retry if more than half are unknown
        return unknown_count > len(speaker_labels) / 2

    def _call_llm_for_analysis(self, prompt: str, episode_title: str) -> Dict:
        """
        Call LLM with the analysis prompt.

        Args:
            prompt: Full prompt for analysis
            episode_title: Episode title for logging

        Returns:
            Parsed analysis dict
        """
        try:
            logging.debug(f'Analyzing speakers for: {episode_title}')

            response = self.client.models.generate_content(
                model=self.model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    temperature=0.1,  # Low temperature for factual analysis
                    max_output_tokens=8192  # Increased to handle 4+ speakers with evidence
                )
            )

            if not response.text:
                logging.error(f'Empty response from API for: {episode_title}')
                raise ValueError("Empty response from API")

            # Parse JSON response
            response_text = response.text.strip()
            logging.debug(f'Raw LLM response (first 500 chars): {response_text[:500]}')

            # Handle markdown code blocks
            if response_text.startswith('```'):
                lines = response_text.split('\n')
                # Find the closing ```
                end_idx = len(lines) - 1
                for i, line in enumerate(lines[1:], 1):
                    if line.strip() == '```':
                        end_idx = i
                        break
                response_text = '\n'.join(lines[1:end_idx])
                if response_text.startswith('json'):
                    response_text = response_text[4:].strip()

            analysis = json.loads(response_text)

            # Log results
            speakers = analysis.get('speakers', {})
            identified_count = sum(1 for s in speakers.values() if s.get('name', 'Unknown') != 'Unknown')
            logging.info(f'Speaker analysis complete for: {episode_title} - identified {identified_count}/{len(speakers)} speakers')

            for label, info in speakers.items():
                name = info.get('name', 'Unknown')
                confidence = info.get('confidence', 'unknown')
                logging.info(f'  {label}: {name} [{confidence}]')

            return analysis

        except json.JSONDecodeError as e:
            logging.error(f'JSON parse error for {episode_title}: {e}')
            logging.error(f'Response text: {response_text[:1000] if response_text else "empty"}')
            return {
                "podcast_format": "unknown",
                "host_role": None,
                "speakers": {},
                "notes": f"JSON parse failed: {str(e)}"
            }
        except Exception as e:
            logging.error(f'Error analyzing speakers for {episode_title}: {e}')
            return {
                "podcast_format": "unknown",
                "host_role": None,
                "speakers": {},
                "notes": f"Analysis failed: {str(e)}"
            }

    def enrich_transcript(
        self,
        transcript_text: str,
        speaker_mapping: Dict,
        include_original: bool = True
    ) -> str:
        """
        Enrich transcript with identified speaker names.

        Args:
            transcript_text: Original transcript text
            speaker_mapping: Dict mapping original labels to identified info
            include_original: Whether to show original label alongside name

        Returns:
            Enriched transcript text
        """
        enriched_lines = []
        enriched_lines.append("="*80)
        enriched_lines.append("ENRICHED TRANSCRIPT WITH SPEAKER IDENTIFICATION")
        enriched_lines.append("="*80)
        enriched_lines.append("")

        # Add speaker identification summary
        enriched_lines.append("IDENTIFIED SPEAKERS:")
        for original_label, info in speaker_mapping.items():
            name = info.get('name', 'Unknown')
            role = info.get('role', '')
            confidence = info.get('confidence', 'unknown')

            if role:
                enriched_lines.append(f"  {original_label} → {name} ({role}) [confidence: {confidence}]")
            else:
                enriched_lines.append(f"  {original_label} → {name} [confidence: {confidence}]")

            # Show evidence
            evidence = info.get('evidence', [])
            if evidence:
                for clue in evidence[:2]:  # Show first 2 clues
                    enriched_lines.append(f"    • {clue}")

        enriched_lines.append("")
        enriched_lines.append("="*80)
        enriched_lines.append("TRANSCRIPT")
        enriched_lines.append("="*80)
        enriched_lines.append("")

        # Process transcript line by line
        for line in transcript_text.split('\n'):
            # Check if line starts with a speaker label
            modified = False
            for original_label, info in speaker_mapping.items():
                if line.startswith(f'[{original_label}]'):
                    name = info.get('name', 'Unknown')

                    if include_original and name != 'Unknown':
                        # Show both: [Original → Name]:
                        new_label = f'[{original_label} → {name}]'
                    elif name != 'Unknown':
                        # Show only identified name
                        new_label = f'[{name}]'
                    else:
                        # Keep original if unknown
                        new_label = f'[{original_label}]'

                    enriched_lines.append(line.replace(f'[{original_label}]', new_label, 1))
                    modified = True
                    break

            if not modified:
                enriched_lines.append(line)

        return '\n'.join(enriched_lines)


def get_output_filenames(input_file: Path, output_dir: Path) -> tuple[Path, Path, Path, Path]:
    """
    Get output filenames for both full and shortened versions.

    Returns:
        Tuple of (full_transcript, full_analysis, short_transcript, short_analysis)
    """
    # Full filenames
    full_transcript = output_dir / input_file.name
    full_analysis = output_dir / f'{input_file.stem}_analysis.json'

    # Shortened filenames
    parts = input_file.stem.split('_', 1)
    if parts[0].isdigit() or parts[0].lstrip('0').isdigit():
        episode_num = parts[0]
        title_part = parts[1][:100] if len(parts) > 1 else 'episode'
        short_transcript = output_dir / f"{episode_num}_{title_part}{input_file.suffix}"
        short_analysis = output_dir / f"{episode_num}_analysis.json"
    else:
        truncated = input_file.stem[:200]
        short_transcript = output_dir / f"{truncated}{input_file.suffix}"
        short_analysis = output_dir / f"{input_file.stem[:240]}_analysis.json"

    return full_transcript, full_analysis, short_transcript, short_analysis


def is_already_enriched(input_file: Path, output_dir: Path) -> bool:
    """
    Check if transcript has already been enriched.
    Checks for both full and shortened filename variations.

    Returns:
        True if enriched files exist, False otherwise
    """
    full_trans, full_analysis, short_trans, short_analysis = get_output_filenames(input_file, output_dir)

    # Check if either full or shortened versions exist
    # Wrap in try-except since .exists() can fail on too-long filenames
    try:
        full_trans_exists = full_trans.exists()
    except OSError:
        full_trans_exists = False

    try:
        full_analysis_exists = full_analysis.exists()
    except OSError:
        full_analysis_exists = False

    try:
        short_trans_exists = short_trans.exists()
    except OSError:
        short_trans_exists = False

    try:
        short_analysis_exists = short_analysis.exists()
    except OSError:
        short_analysis_exists = False

    transcript_exists = full_trans_exists or short_trans_exists
    analysis_exists = full_analysis_exists or short_analysis_exists

    return transcript_exists and analysis_exists


def process_single_transcript(
    input_file: Path,
    output_dir: Path,
    identifier: SpeakerIdentifier,
    verbose: bool = True,
    force: bool = False,
    print_lock: Optional[threading.Lock] = None
) -> Dict:
    """
    Process a single transcript file.

    Args:
        input_file: Path to input transcript file
        output_dir: Output directory
        identifier: SpeakerIdentifier instance
        verbose: Show detailed progress
        force: Force re-processing even if files exist
        print_lock: Lock for thread-safe printing

    Returns:
        Dict with processing results
    """
    def safe_print(msg):
        """Thread-safe print."""
        if print_lock:
            with print_lock:
                print(msg)
        else:
            print(msg)

    try:
        # Check if already enriched (unless force mode)
        if not force and is_already_enriched(input_file, output_dir):
            if verbose:
                safe_print(f'⏭️  Skipping {input_file.name} (already enriched)')
            else:
                safe_print(f'⏭️  {input_file.name}')
            return {'status': 'skipped', 'reason': 'already enriched'}

        # Read transcript
        if verbose:
            safe_print(f'\n{"="*80}')
            safe_print(f'Processing: {input_file.name}')
            safe_print(f'{"="*80}')

        with open(input_file, 'r', encoding='utf-8') as f:
            transcript_text = f.read()

        if not transcript_text.strip():
            safe_print(f'⚠️  Empty file: {input_file.name}')
            return {'status': 'skipped', 'reason': 'empty file'}

        # Extract episode title from filename
        episode_title = input_file.stem

        # Analyze speakers
        if verbose:
            safe_print(f'🔍 Analyzing speakers...')

        analysis = identifier.analyze_speakers(transcript_text, episode_title)

        # Extract speakers from analysis
        speakers = analysis.get('speakers', {})

        # Display analysis results
        if verbose:
            safe_print(f'\n📊 Speaker Analysis Results:')
            safe_print(f'  Format: {analysis.get("podcast_format", "unknown")}')

            for speaker_label, info in speakers.items():
                name = info.get('name', 'Unknown')
                role = info.get('role', '')
                confidence = info.get('confidence', 'unknown')

                if role:
                    safe_print(f'  {speaker_label}: {name} ({role}) [{confidence}]')
                else:
                    safe_print(f'  {speaker_label}: {name} [{confidence}]')

        # Enrich transcript
        if verbose:
            safe_print(f'\n✍️  Enriching transcript...')

        enriched_text = identifier.enrich_transcript(
            transcript_text=transcript_text,
            speaker_mapping=speakers,
            include_original=False
        )

        # Save enriched transcript
        output_file = output_dir / input_file.name

        # Handle long filenames (filesystem limit is typically 255 chars)
        if len(output_file.name) > 255:
            # Extract episode number if present (e.g., "001_" or "1_")
            parts = input_file.stem.split('_', 1)
            if parts[0].isdigit() or parts[0].lstrip('0').isdigit():
                episode_num = parts[0]
                # Keep first 100 chars of title after episode number
                title_part = parts[1][:100] if len(parts) > 1 else 'episode'
                new_name = f"{episode_num}_{title_part}{input_file.suffix}"
                output_file = output_dir / new_name
                safe_print(f'⚠️  Filename too long, shortened to: {new_name}')
            else:
                # No episode number, just truncate
                truncated = input_file.stem[:200]
                output_file = output_dir / f"{truncated}{input_file.suffix}"
                safe_print(f'⚠️  Filename too long, truncated to: {truncated}{input_file.suffix}')

        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(enriched_text)

        # Save analysis JSON with similar length handling
        analysis_filename = f'{input_file.stem}_analysis.json'
        if len(analysis_filename) > 255:
            parts = input_file.stem.split('_', 1)
            if parts[0].isdigit() or parts[0].lstrip('0').isdigit():
                episode_num = parts[0]
                analysis_filename = f"{episode_num}_analysis.json"
            else:
                analysis_filename = f"{input_file.stem[:240]}_analysis.json"

        analysis_file = output_dir / analysis_filename
        with open(analysis_file, 'w', encoding='utf-8') as f:
            json.dump(analysis, f, indent=2)

        if verbose:
            safe_print(f'\n✓ Saved:')
            safe_print(f'  Transcript: {output_file}')
            safe_print(f'  Analysis:   {analysis_file}')

        return {
            'status': 'success',
            'input': str(input_file),
            'output': str(output_file),
            'analysis': analysis
        }

    except Exception as e:
        safe_print(f'❌ Error processing {input_file.name}: {e}')
        logging.error(f'Error processing {input_file}: {e}', exc_info=True)
        return {'status': 'failed', 'error': str(e)}


def find_transcript_files(
    input_path: Optional[Path] = None,
    pattern: Optional[str] = None,
    episode_number: Optional[int] = None
) -> List[Path]:
    """
    Find transcript files to process.

    Args:
        input_path: Path to file or directory
        pattern: Pattern to match files
        episode_number: Specific episode number

    Returns:
        List of transcript file paths
    """
    # Default to 'transcripts' directory
    if not input_path:
        input_path = Path('transcripts')

    # If specific file provided
    if input_path.is_file():
        if input_path.suffix == '.txt':
            return [input_path]
        else:
            logging.warning(f'File {input_path} is not a .txt file')
            return []

    # If directory provided
    if input_path.is_dir():
        all_files = sorted(input_path.glob('*.txt'))

        # Filter by episode number
        if episode_number is not None:
            # Look for files starting with episode number (e.g., "001_", "1_", etc.)
            matching = [
                f for f in all_files
                if f.stem.split('_')[0].lstrip('0') == str(episode_number)
            ]
            return matching

        # Filter by pattern
        if pattern:
            matching = [
                f for f in all_files
                if pattern.lower() in f.name.lower()
            ]
            return matching

        return all_files

    logging.error(f'Path not found: {input_path}')
    return []


def main():
    """Main execution function."""
    parser = argparse.ArgumentParser(
        description='Enrich podcast transcripts with speaker identification using Gemini LLM',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Process all transcripts/ -> output to transcripts-with_id/
  python enrich_transcripts.py

  # Process specific file -> output to speaker_id/
  python enrich_transcripts.py path/to/episode.txt

  # Process episode 5 from transcripts/ -> output to transcripts-with_id/
  python enrich_transcripts.py 5

  # Process files matching pattern
  python enrich_transcripts.py "interview"

  # Process custom directory -> output to podcasts-with_id/
  python enrich_transcripts.py --input-dir podcasts

  # Custom input and output directories
  python enrich_transcripts.py --input-dir podcasts --output-dir identified

  # Process with custom concurrency (default is 10)
  python enrich_transcripts.py --concurrent 5

  # Process sequentially (1 at a time)
  python enrich_transcripts.py --concurrent 1

  # Force re-process existing files
  python enrich_transcripts.py --force
        """
    )

    parser.add_argument(
        'target',
        nargs='?',
        help='File path, episode number, or search pattern'
    )
    parser.add_argument(
        '--input-dir',
        type=Path,
        default=Path('transcripts'),
        help='Input directory containing transcripts (default: transcripts/)'
    )
    parser.add_argument(
        '--output-dir',
        type=Path,
        default=None,
        help='Output directory for enriched transcripts (default: <input-dir>-with_id or speaker_id/)'
    )
    parser.add_argument(
        '--concurrent',
        type=int,
        default=10,
        help='Number of concurrent processes (default: 10)'
    )
    parser.add_argument(
        '--model',
        default='gemini-2.5-flash',
        help='Gemini model to use (default: gemini-2.5-flash)'
    )
    parser.add_argument(
        '--force',
        action='store_true',
        help='Force re-processing even if files already exist'
    )

    args = parser.parse_args()

    # Get API key
    api_key = os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')
    if not api_key:
        print('Error: GOOGLE_API_KEY environment variable not set')
        print('Set it with: export GOOGLE_API_KEY="your-api-key"')
        sys.exit(1)

    # Find files to process
    episode_num = None
    pattern = None
    input_path = args.input_dir

    if args.target:
        # Check if target is a path
        target_path = Path(args.target)
        if target_path.exists():
            input_path = target_path
        # Check if target is a number
        elif args.target.isdigit():
            episode_num = int(args.target)
        # Otherwise treat as pattern
        else:
            pattern = args.target

    files = find_transcript_files(input_path, pattern, episode_num)

    # Auto-generate output directory name if not explicitly provided
    if args.output_dir is None:
        if input_path.is_dir():
            # Use input directory name with "-with_id" suffix
            args.output_dir = Path(f"{input_path}-with_id")
        else:
            # For single files, use default directory
            args.output_dir = Path('speaker_id')

    # Create output directory
    args.output_dir.mkdir(parents=True, exist_ok=True)

    if not files:
        print(f'No transcript files found')
        if pattern:
            print(f'  Pattern: {pattern}')
        if episode_num:
            print(f'  Episode: {episode_num}')
        print(f'  Input directory: {args.input_dir}')
        sys.exit(1)

    print(f'\n{"="*80}')
    print(f'SPEAKER IDENTIFICATION ENRICHMENT')
    print(f'{"="*80}')
    print(f'Found {len(files)} transcript(s) to process')
    print(f'Input:  {args.input_dir}')
    print(f'Output: {args.output_dir}')
    print(f'Model:  {args.model}')
    print(f'Mode:   {"Concurrent" if args.concurrent > 1 else "Sequential"} ({args.concurrent} worker{"s" if args.concurrent > 1 else ""})')
    print(f'{"="*80}\n')

    # Initialize identifier
    identifier = SpeakerIdentifier(api_key=api_key, model=args.model)

    # Process files
    results = {'success': 0, 'failed': 0, 'skipped': 0}
    print_lock = threading.Lock() if args.concurrent > 1 else None

    if args.concurrent > 1:
        # Concurrent processing
        with ThreadPoolExecutor(max_workers=args.concurrent) as executor:
            futures = {
                executor.submit(
                    process_single_transcript,
                    file,
                    args.output_dir,
                    identifier,
                    verbose=False,  # Simplified output in concurrent mode
                    force=args.force,
                    print_lock=print_lock
                ): file for file in files
            }

            for future in as_completed(futures):
                file = futures[future]
                try:
                    result = future.result()
                    status = result.get('status', 'unknown')
                    results[status] = results.get(status, 0) + 1

                    # Print result
                    with print_lock:
                        if status == 'success':
                            analysis = result.get('analysis', {})
                            speakers = analysis.get('speakers', {})
                            names = [info.get('name', 'Unknown') for info in speakers.values()]
                            print(f'✓ {file.name}: {", ".join(names)}')
                        elif status == 'failed':
                            print(f'✗ {file.name}: {result.get("error", "Unknown error")}')

                except Exception as e:
                    with print_lock:
                        print(f'✗ {file.name}: {e}')
                    results['failed'] = results.get('failed', 0) + 1

    else:
        # Sequential processing
        for file in files:
            result = process_single_transcript(
                file,
                args.output_dir,
                identifier,
                verbose=True,
                force=args.force,
                print_lock=None
            )
            status = result.get('status', 'unknown')
            results[status] = results.get(status, 0) + 1

    # Print summary
    print(f'\n{"="*80}')
    print(f'SUMMARY')
    print(f'{"="*80}')
    print(f'Total:    {len(files)}')
    print(f'Success:  {results.get("success", 0)}')
    print(f'Failed:   {results.get("failed", 0)}')
    print(f'Skipped:  {results.get("skipped", 0)}')
    print(f'{"="*80}\n')


if __name__ == '__main__':
    main()

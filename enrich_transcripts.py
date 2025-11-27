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

    def __init__(self, api_key: str, model: str = 'gemini-2.5-flash'):
        """
        Initialize speaker identifier.

        Args:
            api_key: Google API key
            model: Gemini model to use (gemini-2.5-flash or gemini-2.0-flash-exp)
        """
        self.client = genai.Client(api_key=api_key)
        self.model = model
        logging.info(f'Speaker identifier initialized with {model}')

    def analyze_speakers(self, transcript_text: str, episode_title: str = "Unknown") -> Dict:
        """
        Analyze transcript to identify speakers.

        Args:
            transcript_text: Full transcript text with speaker labels
            episode_title: Episode title for context

        Returns:
            Dict with speaker mappings and analysis
        """
        # Extract first 8000 characters for analysis (to stay within token limits)
        analysis_text = transcript_text[:8000] if len(transcript_text) > 8000 else transcript_text

        prompt = f"""Analyze this podcast transcript to identify who each speaker is.

Episode: {episode_title}

Transcript excerpt:
{analysis_text}

Analyze the conversation to determine:
1. Who is each speaker (real name, role, title)?
2. What clues reveal their identity (self-introductions, how others address them, context)?
3. What is the format/structure of this podcast (interview, panel, solo, etc.)?

Look for:
- Direct introductions ("I'm John Smith, CEO of...")
- How speakers address each other ("Thanks for having me, Sarah")
- References to roles/companies ("As the founder of X...")
- Host vs guest dynamics

Respond with ONLY valid JSON:
{{
  "podcast_format": "<interview|panel|solo|conversation>",
  "host_role": "<which speaker label is the host, if applicable>",
  "speakers": {{
    "Speaker A": {{
      "name": "<identified name or 'Unknown'>",
      "role": "<title/role if mentioned>",
      "confidence": "<high|medium|low>",
      "evidence": ["<clue 1>", "<clue 2>"]
    }},
    "Speaker B": {{
      "name": "<identified name or 'Unknown'>",
      "role": "<title/role if mentioned>",
      "confidence": "<high|medium|low>",
      "evidence": ["<clue 1>", "<clue 2>"]
    }}
  }},
  "notes": "<any additional context>"
}}"""

        try:
            logging.debug(f'Analyzing speakers for: {episode_title}')

            response = self.client.models.generate_content(
                model=self.model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    temperature=0.1,  # Low temperature for factual analysis
                    max_output_tokens=2048
                )
            )

            if not response.text:
                raise ValueError("Empty response from API")

            # Parse JSON response
            response_text = response.text.strip()

            # Handle markdown code blocks
            if response_text.startswith('```'):
                lines = response_text.split('\n')
                response_text = '\n'.join(lines[1:-1]) if len(lines) > 2 else response_text
                if response_text.startswith('json'):
                    response_text = response_text[4:].strip()

            analysis = json.loads(response_text)

            logging.info(f'Speaker analysis complete for: {episode_title}')
            return analysis

        except Exception as e:
            logging.error(f'Error analyzing speakers: {e}')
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

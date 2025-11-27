#!/usr/bin/env python3
"""
Tests for speaker identification enrichment.

Run with:
    pytest tests/test_enrich_transcripts.py -v
    python tests/test_enrich_transcripts.py  # Direct execution
"""

import os
import sys
import unittest
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from enrich_transcripts import SpeakerIdentifier


class TestSpeakerIdentifier(unittest.TestCase):
    """Tests for SpeakerIdentifier class."""

    @classmethod
    def setUpClass(cls):
        """Set up test fixtures."""
        cls.api_key = os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')
        if not cls.api_key:
            raise unittest.SkipTest("GOOGLE_API_KEY or GEMINI_API_KEY not set")

        cls.identifier = SpeakerIdentifier(api_key=cls.api_key)

        # Test transcript file path - the original (unenriched) transcript
        cls.test_transcript_path = Path("/Users/eden/Documents/Podcast Content/test/transcriptions/001_Female Hormone Health, PCOS, Endometriosis, Fertility & Breast Cancer _ Dr. Thaïs Aliabadi.txt")

        # Alternative: If running from different location, try relative to project
        if not cls.test_transcript_path.exists():
            # Try to find any .txt file in test fixtures
            test_fixtures = Path(__file__).parent / "fixtures"
            if test_fixtures.exists():
                txt_files = list(test_fixtures.glob("*.txt"))
                if txt_files:
                    cls.test_transcript_path = txt_files[0]

    def test_extract_speaker_labels(self):
        """Test extraction of speaker labels from transcript."""
        sample_text = """
[Speaker A]:
Hello everyone.

[Speaker B]:
Thanks for having me.

[Speaker A]:
Let's get started.

[Speaker C]:
Welcome to the show.
"""
        labels = self.identifier._extract_speaker_labels(sample_text)
        self.assertEqual(labels, ['Speaker A', 'Speaker B', 'Speaker C'])

    def test_find_intro_sections(self):
        """Test finding introduction sections."""
        sample_text = """
[Speaker A]:
Some random talk here.

[Speaker B]:
More random talk.

[Speaker C]:
Welcome to the Huberman Lab Podcast where we discuss science.

[Speaker B]:
I'm Andrew Huberman and I'm a professor of Neurobiology.

[Speaker A]:
Thank you for having me, I'm Dr. Smith.
"""
        sections = self.identifier._find_intro_sections(sample_text)

        # Should find sections with "Welcome to", "I'm", "professor of", "Dr."
        self.assertGreater(len(sections), 0)

        # Check that introduction patterns were found
        found_patterns = []
        for section in sections:
            if "Welcome to" in section:
                found_patterns.append("Welcome to")
            if "I'm Andrew" in section or "I'm a professor" in section:
                found_patterns.append("I'm")
            if "Dr. Smith" in section:
                found_patterns.append("Dr.")

        self.assertGreater(len(found_patterns), 0, "Should find at least one intro pattern")

    def test_build_analysis_text(self):
        """Test building optimized analysis text."""
        # Create a long transcript
        sample_text = "Beginning content. " * 500  # ~9500 chars
        sample_text += "\n[Speaker A]:\nI'm John Smith, CEO of Example Corp.\n"
        sample_text += "Middle content. " * 500
        sample_text += "\n[Speaker B]:\nWelcome to the podcast.\n"
        sample_text += "End content. " * 500

        analysis_text = self.identifier._build_analysis_text(sample_text)

        # Should include beginning
        self.assertIn("BEGINNING OF TRANSCRIPT", analysis_text)

        # Should include intro sections with patterns
        self.assertIn("CEO of", analysis_text)

    def test_analysis_needs_retry_empty_speakers(self):
        """Test retry detection with empty speakers."""
        result = {"speakers": {}}
        labels = ["Speaker A", "Speaker B"]

        self.assertTrue(self.identifier._analysis_needs_retry(result, labels))

    def test_analysis_needs_retry_all_unknown(self):
        """Test retry detection when all speakers are unknown."""
        result = {
            "speakers": {
                "Speaker A": {"name": "Unknown"},
                "Speaker B": {"name": "Unknown"}
            }
        }
        labels = ["Speaker A", "Speaker B"]

        self.assertTrue(self.identifier._analysis_needs_retry(result, labels))

    def test_analysis_needs_retry_partial_identification(self):
        """Test retry detection with partial identification."""
        result = {
            "speakers": {
                "Speaker A": {"name": "John Smith"},
                "Speaker B": {"name": "Unknown"}
            }
        }
        labels = ["Speaker A", "Speaker B"]

        # Half identified, should not retry
        self.assertFalse(self.identifier._analysis_needs_retry(result, labels))

    def test_huberman_transcript_speaker_identification(self):
        """
        Integration test: Verify speaker identification on real Huberman Lab transcript.

        This test uses the actual transcript file that previously failed to identify speakers.
        Expected speakers:
        - Speaker C: Andrew Huberman (host)
        - Speaker A: Dr. Thaïs Aliabadi (guest)
        - Speaker B: Andrew Huberman (same as C, likely transcription artifact)
        """
        if not self.test_transcript_path.exists():
            self.skipTest(f"Test transcript not found: {self.test_transcript_path}")

        # Read transcript
        with open(self.test_transcript_path, 'r', encoding='utf-8') as f:
            transcript_text = f.read()

        # Get episode title from filename
        episode_title = self.test_transcript_path.stem

        # Analyze speakers
        result = self.identifier.analyze_speakers(transcript_text, episode_title)

        # Verify structure
        self.assertIn('speakers', result)
        self.assertIn('podcast_format', result)

        speakers = result.get('speakers', {})

        # Should identify at least some speakers
        self.assertGreater(len(speakers), 0, "Should identify at least one speaker")

        # Check that we identified actual names (not all Unknown)
        identified_names = [
            info.get('name', 'Unknown')
            for info in speakers.values()
            if info.get('name', 'Unknown') != 'Unknown'
        ]

        self.assertGreater(
            len(identified_names), 0,
            f"Should identify at least one speaker name. Got: {speakers}"
        )

        # Verify specific expected identifications
        all_names = ' '.join(identified_names).lower()

        # Should identify Andrew Huberman (host)
        huberman_identified = 'andrew' in all_names or 'huberman' in all_names

        # Should identify Dr. Thaïs Aliabadi (guest) - name in episode title
        aliabadi_identified = 'thais' in all_names or 'aliabadi' in all_names or 'thaïs' in all_names

        self.assertTrue(
            huberman_identified or aliabadi_identified,
            f"Should identify at least Andrew Huberman or Dr. Aliabadi. Got names: {identified_names}"
        )

        # Print results for debugging
        print(f"\n=== Speaker Identification Results ===")
        print(f"Podcast format: {result.get('podcast_format')}")
        print(f"Host role: {result.get('host_role')}")
        for label, info in speakers.items():
            name = info.get('name', 'Unknown')
            role = info.get('role', '')
            confidence = info.get('confidence', 'unknown')
            evidence = info.get('evidence', [])
            print(f"  {label}: {name}")
            print(f"    Role: {role}")
            print(f"    Confidence: {confidence}")
            print(f"    Evidence: {evidence[:2]}")  # First 2 pieces of evidence
        print(f"Notes: {result.get('notes', '')}")


class TestIntroPatterns(unittest.TestCase):
    """Tests for introduction pattern detection."""

    def setUp(self):
        """Set up test fixtures."""
        self.patterns = SpeakerIdentifier.INTRO_PATTERNS

    def test_intro_patterns_exist(self):
        """Verify intro patterns are defined."""
        self.assertGreater(len(self.patterns), 0)

    def test_common_patterns_included(self):
        """Verify common introduction patterns are included."""
        pattern_text = ' '.join(self.patterns).lower()

        self.assertIn("i'm", pattern_text)
        self.assertIn("welcome", pattern_text)
        self.assertIn("host", pattern_text)
        self.assertIn("guest", pattern_text)
        self.assertIn("professor", pattern_text)
        self.assertIn("dr.", pattern_text)


if __name__ == '__main__':
    # Run tests with verbose output
    unittest.main(verbosity=2)

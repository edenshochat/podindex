#!/usr/bin/env python3
"""
RSS Hound - Integrated podcast downloader, transcriber, and enricher.

A GUI application that:
1. Downloads podcast episodes from RSS feeds with concurrency
2. Automatically transcribes episodes as they complete (AssemblyAI)
3. Enriches transcripts with speaker identification (Gemini)
4. Creates a shared episodes.txt with speaker information

Usage:
    python rss_hound.py
"""

import os
import sys
import argparse
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from pathlib import Path
import threading
import queue
import time
import json
import logging
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any
from enum import Enum, auto
from dotenv import load_dotenv

# Import core functionality from existing scripts
import feedparser
import requests
from dateutil import parser as date_parser

# Load environment variables - handle PyInstaller bundle
def get_resource_path(relative_path):
    """Get absolute path to resource, works for dev and for PyInstaller bundle."""
    if hasattr(sys, '_MEIPASS'):
        # Running as PyInstaller bundle
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path)

# Try to load .env from bundle first, then from current directory
env_path = get_resource_path('.env')
if os.path.exists(env_path):
    load_dotenv(env_path)
else:
    load_dotenv()  # Fallback to default behavior

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)


class DatePickerDialog(tk.Toplevel):
    """Simple calendar date picker dialog."""

    def __init__(self, parent, title="Select Date", initial_date=None):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()

        self.result = None

        # Initialize to current date or provided date
        if initial_date:
            try:
                self.current_date = datetime.strptime(initial_date, '%Y-%m-%d')
            except ValueError:
                self.current_date = datetime.now()
        else:
            self.current_date = datetime.now()

        self.selected_date = self.current_date

        self._create_widgets()
        self._update_calendar()

        # Center on parent
        self.geometry(f"+{parent.winfo_rootx() + 50}+{parent.winfo_rooty() + 50}")

        self.wait_window(self)

    def _create_widgets(self):
        """Create calendar widgets."""
        # Navigation frame
        nav_frame = ttk.Frame(self)
        nav_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(nav_frame, text="◀◀", width=3, command=self._prev_year).pack(side=tk.LEFT)
        ttk.Button(nav_frame, text="◀", width=3, command=self._prev_month).pack(side=tk.LEFT)

        self.month_year_label = ttk.Label(nav_frame, text="", font=('Arial', 11, 'bold'))
        self.month_year_label.pack(side=tk.LEFT, expand=True)

        ttk.Button(nav_frame, text="▶", width=3, command=self._next_month).pack(side=tk.RIGHT)
        ttk.Button(nav_frame, text="▶▶", width=3, command=self._next_year).pack(side=tk.RIGHT)

        # Calendar frame
        self.cal_frame = ttk.Frame(self)
        self.cal_frame.pack(fill=tk.BOTH, expand=True, padx=5)

        # Day headers
        days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        for i, day in enumerate(days):
            lbl = ttk.Label(self.cal_frame, text=day, font=('Arial', 9, 'bold'))
            lbl.grid(row=0, column=i, padx=2, pady=2)

        # Day buttons (6 rows x 7 cols)
        self.day_buttons = []
        for row in range(6):
            row_buttons = []
            for col in range(7):
                btn = tk.Button(
                    self.cal_frame,
                    text="",
                    width=3,
                    relief=tk.FLAT,
                    command=lambda r=row, c=col: self._select_day(r, c)
                )
                btn.grid(row=row + 1, column=col, padx=1, pady=1)
                row_buttons.append(btn)
            self.day_buttons.append(row_buttons)

        # Button frame
        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(btn_frame, text="Today", command=self._select_today).pack(side=tk.LEFT)
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(btn_frame, text="OK", command=self._confirm).pack(side=tk.RIGHT, padx=5)

    def _update_calendar(self):
        """Update calendar display for current month."""
        import calendar

        self.month_year_label.config(
            text=self.current_date.strftime('%B %Y')
        )

        # Get calendar for month
        cal = calendar.Calendar(firstweekday=0)  # Monday first
        month_days = cal.monthdayscalendar(
            self.current_date.year,
            self.current_date.month
        )

        # Pad to 6 rows
        while len(month_days) < 6:
            month_days.append([0] * 7)

        today = datetime.now().date()

        for row_idx, week in enumerate(month_days):
            for col_idx, day in enumerate(week):
                btn = self.day_buttons[row_idx][col_idx]

                if day == 0:
                    btn.config(text="", state=tk.DISABLED, bg='#f0f0f0')
                else:
                    btn.config(text=str(day), state=tk.NORMAL)

                    # Highlight today
                    current = datetime(
                        self.current_date.year,
                        self.current_date.month,
                        day
                    ).date()

                    if current == today:
                        btn.config(bg='#e3f2fd')
                    elif current == self.selected_date.date():
                        btn.config(bg='#2196f3', fg='white')
                    else:
                        btn.config(bg='white', fg='black')

    def _prev_month(self):
        """Go to previous month."""
        if self.current_date.month == 1:
            self.current_date = self.current_date.replace(year=self.current_date.year - 1, month=12)
        else:
            self.current_date = self.current_date.replace(month=self.current_date.month - 1)
        self._update_calendar()

    def _next_month(self):
        """Go to next month."""
        if self.current_date.month == 12:
            self.current_date = self.current_date.replace(year=self.current_date.year + 1, month=1)
        else:
            self.current_date = self.current_date.replace(month=self.current_date.month + 1)
        self._update_calendar()

    def _prev_year(self):
        """Go to previous year."""
        self.current_date = self.current_date.replace(year=self.current_date.year - 1)
        self._update_calendar()

    def _next_year(self):
        """Go to next year."""
        self.current_date = self.current_date.replace(year=self.current_date.year + 1)
        self._update_calendar()

    def _select_day(self, row, col):
        """Select a day from the calendar."""
        btn = self.day_buttons[row][col]
        day_text = btn.cget('text')
        if day_text:
            day = int(day_text)
            self.selected_date = datetime(
                self.current_date.year,
                self.current_date.month,
                day
            )
            self._update_calendar()

    def _select_today(self):
        """Select today's date."""
        self.selected_date = datetime.now()
        self.current_date = self.selected_date
        self._update_calendar()

    def _confirm(self):
        """Confirm selection and close."""
        self.result = self.selected_date.strftime('%Y-%m-%d')
        self.destroy()


class EpisodeStatus(Enum):
    """Status states for an episode in the pipeline."""
    PENDING = auto()
    DOWNLOADING = auto()
    DOWNLOADED = auto()
    EXTRACTING_AUDIO = auto()
    UPLOADING = auto()
    TRANSCRIBING = auto()
    TRANSCRIBED = auto()
    ENRICHING = auto()
    COMPLETE = auto()
    FAILED = auto()
    SKIPPED = auto()


@dataclass
class Episode:
    """Represents an episode being processed through the pipeline."""
    index: int
    title: str
    media_url: str
    pub_date: Optional[datetime] = None
    filename: Optional[str] = None
    filepath: Optional[Path] = None
    audio_filepath: Optional[Path] = None
    transcript_path: Optional[Path] = None
    enriched_path: Optional[Path] = None
    status: EpisodeStatus = EpisodeStatus.PENDING
    error: Optional[str] = None
    progress: float = 0.0
    speakers: Dict[str, Any] = field(default_factory=dict)


class RSSHoundApp:
    """Main application for RSS Hound."""

    def __init__(self):
        """Initialize the application."""
        self.root = tk.Tk()
        self.root.title("RSS Hound - Podcast Downloader & Transcriber")
        self.root.geometry("1200x800")
        self.root.minsize(900, 600)

        # Episode tracking
        self.episodes: List[Episode] = []
        self.episode_queue = queue.Queue()
        self.transcription_queue = queue.Queue()
        self.enrichment_queue = queue.Queue()

        # Processing flags
        self.is_processing = False
        self.stop_requested = False

        # Thread pools
        self.download_executor: Optional[ThreadPoolExecutor] = None
        self.transcription_executor: Optional[ThreadPoolExecutor] = None
        self.enrichment_executor: Optional[ThreadPoolExecutor] = None

        # Locks for thread-safe operations
        self.log_lock = threading.Lock()
        self.status_lock = threading.Lock()
        self.episodes_file_lock = threading.Lock()

        # Settings persistence
        self.settings_file = Path.home() / '.rss_hound_settings.json'
        self._load_settings()

        # UI Variables
        self.rss_url_var = tk.StringVar()
        default_dir = self._get_default_directory()
        self.target_dir_var = tk.StringVar(value=default_dir)
        self.concurrent_downloads_var = tk.IntVar(value=5)
        self.concurrent_transcriptions_var = tk.IntVar(value=3)
        self.date_filter_var = tk.StringVar(value="6 months")
        self.date_range_start_var = tk.StringVar()
        self.date_range_end_var = tk.StringVar()

        # API Keys
        self.assemblyai_key = os.getenv('ASSEMBLYAI_API_KEY', '')
        self.google_api_key = os.getenv('GOOGLE_API_KEY', '') or os.getenv('GEMINI_API_KEY', '')

        # Color scheme
        self.colors = {
            'bg': '#ffffff',
            'header_bg': '#2196f3',
            'header_fg': '#ffffff',
            'success': '#4caf50',
            'warning': '#ff9800',
            'error': '#f44336',
            'info': '#2196f3',
            'pending': '#9e9e9e',
            'sidebar_bg': '#f5f5f5',
        }

        # Status colors for episodes
        self.status_colors = {
            EpisodeStatus.PENDING: '#9e9e9e',
            EpisodeStatus.DOWNLOADING: '#2196f3',
            EpisodeStatus.DOWNLOADED: '#03a9f4',
            EpisodeStatus.EXTRACTING_AUDIO: '#00bcd4',
            EpisodeStatus.UPLOADING: '#009688',
            EpisodeStatus.TRANSCRIBING: '#4caf50',
            EpisodeStatus.TRANSCRIBED: '#8bc34a',
            EpisodeStatus.ENRICHING: '#cddc39',
            EpisodeStatus.COMPLETE: '#4caf50',
            EpisodeStatus.FAILED: '#f44336',
            EpisodeStatus.SKIPPED: '#607d8b',
        }

        # Build UI
        self._create_ui()

        # Check API keys on startup
        self._check_api_keys()

    def _create_ui(self):
        """Create the main user interface."""
        # Main container
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # === Header Section ===
        header_frame = tk.Frame(main_frame, bg=self.colors['header_bg'], height=60)
        header_frame.pack(fill=tk.X, pady=(0, 10))
        header_frame.pack_propagate(False)

        title_label = tk.Label(
            header_frame,
            text="🐕 RSS Hound",
            font=('Arial', 24, 'bold'),
            bg=self.colors['header_bg'],
            fg=self.colors['header_fg']
        )
        title_label.pack(side=tk.LEFT, padx=20, pady=10)

        subtitle_label = tk.Label(
            header_frame,
            text="Download • Transcribe • Enrich",
            font=('Arial', 12),
            bg=self.colors['header_bg'],
            fg=self.colors['header_fg']
        )
        subtitle_label.pack(side=tk.LEFT, pady=10)

        # === Input Section ===
        input_frame = ttk.LabelFrame(main_frame, text="Configuration", padding="10")
        input_frame.pack(fill=tk.X, pady=(0, 10))

        # RSS URL
        url_frame = ttk.Frame(input_frame)
        url_frame.pack(fill=tk.X, pady=5)

        ttk.Label(url_frame, text="RSS Feed URL:", width=15).pack(side=tk.LEFT)
        self.url_entry = ttk.Entry(url_frame, textvariable=self.rss_url_var, width=80)
        self.url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

        # Date filtering row (with Fetch button on right)
        date_filter_frame = ttk.Frame(input_frame)
        date_filter_frame.pack(fill=tk.X, pady=5)

        ttk.Label(date_filter_frame, text="Date Filter:", width=15).pack(side=tk.LEFT)
        self.date_combo = ttk.Combobox(
            date_filter_frame,
            textvariable=self.date_filter_var,
            values=["1 week", "1 month", "3 months", "6 months", "1 year", "All episodes", "Custom range..."],
            width=15,
            state="readonly"
        )
        self.date_combo.pack(side=tk.LEFT, padx=(5, 10))
        self.date_combo.bind("<<ComboboxSelected>>", self._on_date_filter_changed)

        # Date range inputs (initially hidden)
        self.date_range_frame = ttk.Frame(date_filter_frame)

        ttk.Label(self.date_range_frame, text="From:").pack(side=tk.LEFT, padx=(0, 5))
        self.start_date_entry = ttk.Entry(self.date_range_frame, textvariable=self.date_range_start_var, width=12)
        self.start_date_entry.pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(
            self.date_range_frame,
            text="📅",
            width=3,
            command=self._pick_start_date
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(self.date_range_frame, text="To:").pack(side=tk.LEFT, padx=(0, 5))
        self.end_date_entry = ttk.Entry(self.date_range_frame, textvariable=self.date_range_end_var, width=12)
        self.end_date_entry.pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(
            self.date_range_frame,
            text="📅",
            width=3,
            command=self._pick_end_date
        ).pack(side=tk.LEFT)

        # Fetch button on right side of date filter row
        self.fetch_button = ttk.Button(date_filter_frame, text="Fetch", command=self._fetch_feed)
        self.fetch_button.pack(side=tk.RIGHT, padx=(10, 0))

        # Target Directory
        dir_frame = ttk.Frame(input_frame)
        dir_frame.pack(fill=tk.X, pady=5)

        ttk.Label(dir_frame, text="Output Directory:", width=15).pack(side=tk.LEFT)
        self.dir_entry = ttk.Entry(dir_frame, textvariable=self.target_dir_var, width=80)
        self.dir_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 10))

        ttk.Button(dir_frame, text="Browse...", command=self._browse_directory).pack(side=tk.LEFT)

        # Options row 2 - Concurrency settings
        options_frame2 = ttk.Frame(input_frame)
        options_frame2.pack(fill=tk.X, pady=5)

        ttk.Label(options_frame2, text="Concurrency:", width=15).pack(side=tk.LEFT)
        ttk.Label(options_frame2, text="Downloads:").pack(side=tk.LEFT, padx=(0, 5))
        ttk.Spinbox(options_frame2, from_=1, to=10, width=5, textvariable=self.concurrent_downloads_var).pack(side=tk.LEFT, padx=(0, 20))

        ttk.Label(options_frame2, text="Transcriptions:").pack(side=tk.LEFT, padx=(0, 5))
        ttk.Spinbox(options_frame2, from_=1, to=5, width=5, textvariable=self.concurrent_transcriptions_var).pack(side=tk.LEFT)

        # === Control Buttons ===
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=(0, 10))

        self.start_button = ttk.Button(button_frame, text="▶ Start Processing", command=self._start_processing)
        self.start_button.pack(side=tk.LEFT, padx=5)

        self.stop_button = ttk.Button(button_frame, text="⏹ Stop", command=self._stop_processing, state=tk.DISABLED)
        self.stop_button.pack(side=tk.LEFT, padx=5)

        ttk.Button(button_frame, text="🗑 Clear", command=self._clear_all).pack(side=tk.LEFT, padx=5)

        # Status indicator
        self.status_indicator = tk.Label(
            button_frame,
            text="● Ready",
            font=('Arial', 10),
            fg=self.colors['success']
        )
        self.status_indicator.pack(side=tk.RIGHT, padx=10)

        # === Main Content Area (Paned) ===
        paned = ttk.PanedWindow(main_frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Left: Episode List
        list_frame = ttk.LabelFrame(paned, text="Episodes", padding="5")
        paned.add(list_frame, weight=1)

        # Episode count label
        self.episode_count_label = ttk.Label(list_frame, text="0 episodes")
        self.episode_count_label.pack(anchor=tk.W)

        # Treeview for episodes
        columns = ('status', 'title', 'progress')
        self.episode_tree = ttk.Treeview(list_frame, columns=columns, show='headings', height=20)

        self.episode_tree.heading('status', text='Status')
        self.episode_tree.heading('title', text='Episode Title')
        self.episode_tree.heading('progress', text='Progress')

        self.episode_tree.column('status', width=100, minwidth=80)
        self.episode_tree.column('title', width=350, minwidth=200)
        self.episode_tree.column('progress', width=100, minwidth=80)

        # Scrollbar for treeview
        tree_scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.episode_tree.yview)
        self.episode_tree.configure(yscrollcommand=tree_scroll.set)

        self.episode_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Right: Log Output
        log_frame = ttk.LabelFrame(paned, text="Activity Log", padding="5")
        paned.add(log_frame, weight=1)

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            wrap=tk.WORD,
            font=('Consolas', 9),
            state=tk.DISABLED,
            bg='#1e1e1e',
            fg='#d4d4d4'
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # Configure log text tags
        self.log_text.tag_configure('info', foreground='#4fc3f7')
        self.log_text.tag_configure('success', foreground='#81c784')
        self.log_text.tag_configure('warning', foreground='#ffb74d')
        self.log_text.tag_configure('error', foreground='#e57373')
        self.log_text.tag_configure('timestamp', foreground='#9e9e9e')

        # === Progress Bar ===
        progress_frame = ttk.Frame(main_frame)
        progress_frame.pack(fill=tk.X, pady=(10, 0))

        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(progress_frame, variable=self.progress_var, maximum=100)
        self.progress_bar.pack(fill=tk.X, side=tk.LEFT, expand=True)

        self.progress_label = ttk.Label(progress_frame, text="0%", width=10)
        self.progress_label.pack(side=tk.RIGHT)

    def _check_api_keys(self):
        """Check if required API keys are set."""
        missing = []
        if not self.assemblyai_key:
            missing.append("ASSEMBLYAI_API_KEY")
        if not self.google_api_key:
            missing.append("GOOGLE_API_KEY or GEMINI_API_KEY")

        if missing:
            self.log(f"⚠️  Missing API keys: {', '.join(missing)}", 'warning')
            self.log("Set environment variables or create a .env file", 'warning')

    def _load_settings(self):
        """Load persisted settings from file."""
        self._settings = {}
        try:
            if self.settings_file.exists():
                with open(self.settings_file, 'r') as f:
                    self._settings = json.load(f)
        except Exception as e:
            logging.warning(f"Could not load settings: {e}")

    def _save_settings(self):
        """Save settings to file."""
        try:
            with open(self.settings_file, 'w') as f:
                json.dump(self._settings, f, indent=2)
        except Exception as e:
            logging.warning(f"Could not save settings: {e}")

    def _get_default_directory(self) -> str:
        """Get the default output directory (last used or Documents folder)."""
        # Check for last used directory
        last_dir = self._settings.get('last_directory')
        if last_dir and Path(last_dir).exists():
            return last_dir

        # Default to Documents folder
        documents = Path.home() / "Documents"
        if documents.exists():
            return str(documents)

        # Fallback to home directory
        return str(Path.home())

    def log(self, message: str, level: str = 'info'):
        """Thread-safe logging to the UI."""
        timestamp = datetime.now().strftime("%H:%M:%S")

        def _update():
            self.log_text.config(state=tk.NORMAL)
            self.log_text.insert(tk.END, f"[{timestamp}] ", 'timestamp')
            self.log_text.insert(tk.END, f"{message}\n", level)
            self.log_text.see(tk.END)
            self.log_text.config(state=tk.DISABLED)

        with self.log_lock:
            self.root.after(0, _update)

    def _update_episode_status(self, episode: Episode):
        """Update episode status in the treeview."""
        def _update():
            status_text = episode.status.name.replace('_', ' ').title()
            progress_text = f"{episode.progress:.0f}%" if episode.progress > 0 else ""

            # Find or create the tree item
            item_id = f"ep_{episode.index}"
            if self.episode_tree.exists(item_id):
                self.episode_tree.item(item_id, values=(status_text, episode.title, progress_text))
            else:
                self.episode_tree.insert('', tk.END, iid=item_id, values=(status_text, episode.title, progress_text))

        self.root.after(0, _update)

    def _update_overall_progress(self):
        """Update the overall progress bar."""
        if not self.episodes:
            return

        completed = sum(1 for ep in self.episodes if ep.status in [EpisodeStatus.COMPLETE, EpisodeStatus.SKIPPED, EpisodeStatus.FAILED])
        total = len(self.episodes)
        progress = (completed / total) * 100 if total > 0 else 0

        def _update():
            self.progress_var.set(progress)
            self.progress_label.config(text=f"{progress:.0f}%")

        self.root.after(0, _update)

    def _browse_directory(self):
        """Open directory browser dialog."""
        directory = filedialog.askdirectory(initialdir=self.target_dir_var.get())
        if directory:
            self.target_dir_var.set(directory)
            # Persist the selected directory
            self._settings['last_directory'] = directory
            self._save_settings()

    def _on_date_filter_changed(self, event=None):
        """Handle date filter combobox selection change."""
        filter_str = self.date_filter_var.get()

        if filter_str == "Custom range...":
            # Show date range inputs
            self.date_range_frame.pack(side=tk.LEFT, padx=(10, 0))
            # Set default dates if empty
            if not self.date_range_start_var.get():
                # Default to 6 months ago
                default_start = (datetime.now() - timedelta(days=180)).strftime('%Y-%m-%d')
                self.date_range_start_var.set(default_start)
            if not self.date_range_end_var.get():
                # Default to today
                self.date_range_end_var.set(datetime.now().strftime('%Y-%m-%d'))
        else:
            # Hide date range inputs
            self.date_range_frame.pack_forget()

    def _pick_start_date(self):
        """Open date picker for start date."""
        dialog = DatePickerDialog(
            self.root,
            "Select Start Date",
            self.date_range_start_var.get()
        )
        if dialog.result:
            self.date_range_start_var.set(dialog.result)

    def _pick_end_date(self):
        """Open date picker for end date."""
        dialog = DatePickerDialog(
            self.root,
            "Select End Date",
            self.date_range_end_var.get()
        )
        if dialog.result:
            self.date_range_end_var.set(dialog.result)

    def _fetch_feed(self):
        """Fetch and parse the RSS feed."""
        url = self.rss_url_var.get().strip()
        if not url:
            messagebox.showwarning("Input Required", "Please enter an RSS feed URL.")
            return

        self.log(f"Fetching RSS feed: {url}")
        self.status_indicator.config(text="● Fetching...", fg=self.colors['info'])

        def _fetch():
            try:
                feed = feedparser.parse(url)

                if not feed.entries:
                    self.root.after(0, lambda: messagebox.showerror("Error", "No episodes found in feed."))
                    self.root.after(0, lambda: self.status_indicator.config(text="● Ready", fg=self.colors['success']))
                    return

                # Apply date filtering
                filtered_entries = self._filter_by_date(feed.entries)

                self.log(f"Found {len(feed.entries)} episodes, {len(filtered_entries)} after date filter")

                # Create Episode objects and track entries without media
                self.episodes.clear()
                entries_without_media = 0
                for idx, entry in enumerate(filtered_entries, 1):
                    media_url = self._extract_media_url(entry)
                    if not media_url:
                        entries_without_media += 1
                        continue

                    pub_date = self._parse_pub_date(entry)
                    episode = Episode(
                        index=idx,
                        title=entry.get('title', f'Episode_{idx}'),
                        media_url=media_url,
                        pub_date=pub_date
                    )
                    self.episodes.append(episode)

                # Check if no episodes have media URLs
                if not self.episodes:
                    if entries_without_media > 0:
                        error_msg = (
                            f"No downloadable media found!\n\n"
                            f"The feed contains {len(filtered_entries)} entries, but none have "
                            f"audio/video enclosures or media links.\n\n"
                            f"This RSS feed may be:\n"
                            f"• A blog/article feed (not a podcast)\n"
                            f"• Missing media enclosures\n"
                            f"• Using an unsupported media format"
                        )
                    else:
                        error_msg = "No episodes found in feed after applying date filter."

                    self.log(f"No media URLs found in {len(filtered_entries)} entries", 'error')
                    self.root.after(0, lambda msg=error_msg: messagebox.showerror("No Media Found", msg))
                    self.root.after(0, lambda: self.status_indicator.config(text="● Ready", fg=self.colors['success']))
                    return

                # Log if some entries were skipped
                if entries_without_media > 0:
                    self.log(f"Skipped {entries_without_media} entries without media links", 'warning')

                # Update UI
                self.root.after(0, self._populate_episode_list)
                self.root.after(0, lambda: self.status_indicator.config(text="● Ready", fg=self.colors['success']))

            except Exception as e:
                self.log(f"Error fetching feed: {e}", 'error')
                self.root.after(0, lambda: self.status_indicator.config(text="● Error", fg=self.colors['error']))

        threading.Thread(target=_fetch, daemon=True).start()

    def _filter_by_date(self, entries):
        """Filter episodes by the selected date range."""
        filter_str = self.date_filter_var.get()

        if filter_str == "All episodes":
            return entries

        start_date = None
        end_date = None

        if filter_str == "Custom range...":
            # Parse custom date range
            start_str = self.date_range_start_var.get().strip()
            end_str = self.date_range_end_var.get().strip()

            if start_str:
                try:
                    start_date = datetime.strptime(start_str, '%Y-%m-%d')
                except ValueError:
                    self.log(f"Invalid start date format: {start_str}. Use YYYY-MM-DD", 'warning')
                    return entries

            if end_str:
                try:
                    end_date = datetime.strptime(end_str, '%Y-%m-%d')
                    # Set to end of day
                    end_date = end_date.replace(hour=23, minute=59, second=59)
                except ValueError:
                    self.log(f"Invalid end date format: {end_str}. Use YYYY-MM-DD", 'warning')
                    return entries

            if start_date and end_date:
                self.log(f"Filtering: {start_str} to {end_str}")
            elif start_date:
                self.log(f"Filtering: from {start_str}")
            elif end_date:
                self.log(f"Filtering: until {end_str}")
        else:
            # Parse filter to days for preset options
            filter_days = {
                "1 week": 7,
                "1 month": 30,
                "3 months": 90,
                "6 months": 180,
                "1 year": 365,
            }.get(filter_str, 180)

            start_date = datetime.now() - timedelta(days=filter_days)
            end_date = datetime.now()

        filtered = []

        for entry in entries:
            pub_date = self._parse_pub_date(entry)

            # Include entries without dates
            if pub_date is None:
                filtered.append(entry)
                continue

            # Check date range
            if start_date and pub_date < start_date:
                continue
            if end_date and pub_date > end_date:
                continue

            filtered.append(entry)

        return filtered

    def _parse_pub_date(self, entry) -> Optional[datetime]:
        """Parse publication date from RSS entry."""
        if hasattr(entry, 'published_parsed') and entry.published_parsed:
            return datetime(*entry.published_parsed[:6])
        elif hasattr(entry, 'published') and entry.published:
            try:
                return date_parser.parse(entry.published)
            except:
                pass
        elif hasattr(entry, 'updated_parsed') and entry.updated_parsed:
            return datetime(*entry.updated_parsed[:6])
        return None

    def _extract_media_url(self, entry) -> Optional[str]:
        """Extract media URL from RSS entry."""
        if hasattr(entry, 'enclosures') and entry.enclosures:
            return entry.enclosures[0].get('href') or entry.enclosures[0].get('url')
        elif hasattr(entry, 'links'):
            for link in entry.links:
                if link.get('type', '').startswith('audio/'):
                    return link.get('href')
        return None

    def _populate_episode_list(self):
        """Populate the episode treeview."""
        # Clear existing
        for item in self.episode_tree.get_children():
            self.episode_tree.delete(item)

        # Add episodes
        for ep in self.episodes:
            self._update_episode_status(ep)

        self.episode_count_label.config(text=f"{len(self.episodes)} episodes")

    def _start_processing(self):
        """Start the download/transcribe/enrich pipeline."""
        if not self.episodes:
            messagebox.showwarning("No Episodes", "Please fetch an RSS feed first.")
            return

        if not self.assemblyai_key:
            messagebox.showerror("API Key Missing", "Please set ASSEMBLYAI_API_KEY environment variable.")
            return

        self.is_processing = True
        self.stop_requested = False

        self.start_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self.status_indicator.config(text="● Processing...", fg=self.colors['info'])

        # Create output directories
        # Structure:
        #   base_dir/episodes/       - downloaded audio files
        #   base_dir/transcriptions/ - raw transcripts
        #   base_dir/                - enriched transcripts (speaker-identified) in root
        base_dir = Path(self.target_dir_var.get())
        self.episodes_dir = base_dir / "episodes"
        self.transcripts_dir = base_dir / "transcriptions"
        self.enriched_dir = base_dir  # Enriched transcripts go in the root

        for d in [self.episodes_dir, self.transcripts_dir]:
            d.mkdir(parents=True, exist_ok=True)

        # Persist the directory for next time
        self._settings['last_directory'] = str(base_dir)
        self._save_settings()

        self.log(f"Output directory: {base_dir}")
        self.log(f"  Episodes: {self.episodes_dir.name}/")
        self.log(f"  Transcriptions: {self.transcripts_dir.name}/")
        self.log(f"  Enriched: (root)")

        # Start processing threads
        threading.Thread(target=self._run_pipeline, daemon=True).start()

    def _stop_processing(self):
        """Request stop of processing."""
        self.stop_requested = True
        self.log("Stopping... (will complete current operations)", 'warning')
        self.status_indicator.config(text="● Stopping...", fg=self.colors['warning'])

    def _run_pipeline(self):
        """Main processing pipeline."""
        try:
            num_downloads = self.concurrent_downloads_var.get()
            num_transcriptions = self.concurrent_transcriptions_var.get()

            self.log(f"Starting pipeline: {num_downloads} downloads, {num_transcriptions} transcriptions")

            # Initialize transcriber
            from transcribe_episodes import AssemblyAITranscriber
            transcriber = AssemblyAITranscriber(self.assemblyai_key, verbose=False)

            # Initialize speaker identifier if Google API key available
            speaker_identifier = None
            if self.google_api_key:
                try:
                    from enrich_transcripts import SpeakerIdentifier
                    speaker_identifier = SpeakerIdentifier(api_key=self.google_api_key)
                    self.log("Speaker identification enabled")
                except Exception as e:
                    self.log(f"Speaker identification unavailable: {e}", 'warning')

            # Track completed downloads for transcription queue
            transcription_pending = queue.Queue()
            enrichment_pending = queue.Queue()

            # Thread-safe episode completion tracking
            completed_lock = threading.Lock()
            completed_episodes = []

            def download_episode(episode: Episode):
                """Download a single episode."""
                if self.stop_requested:
                    return

                try:
                    episode.status = EpisodeStatus.DOWNLOADING
                    self._update_episode_status(episode)
                    self.log(f"Downloading: {episode.title}")

                    # Generate filename
                    safe_title = self._sanitize_filename(episode.title)
                    extension = os.path.splitext(episode.media_url.split('?')[0])[1] or '.mp3'
                    episode.filename = f"{episode.index:03d}_{safe_title}{extension}"
                    episode.filepath = self.episodes_dir / episode.filename

                    # Skip if already exists
                    if episode.filepath.exists():
                        self.log(f"Already downloaded: {episode.filename}", 'info')
                        episode.status = EpisodeStatus.DOWNLOADED
                        episode.progress = 0  # Reset for next phase
                        self._update_episode_status(episode)
                        transcription_pending.put(episode)
                        return

                    # Download
                    success = self._download_file(episode)

                    if success:
                        episode.status = EpisodeStatus.DOWNLOADED
                        episode.progress = 0  # Reset for next phase
                        self.log(f"✓ Downloaded: {episode.filename}", 'success')
                        transcription_pending.put(episode)
                    else:
                        episode.status = EpisodeStatus.FAILED
                        self.log(f"✗ Download failed: {episode.title}", 'error')

                except Exception as e:
                    episode.status = EpisodeStatus.FAILED
                    episode.error = str(e)
                    self.log(f"✗ Download error: {episode.title} - {e}", 'error')

                self._update_episode_status(episode)
                self._update_overall_progress()

            def transcribe_episode(episode: Episode):
                """Transcribe a single episode."""
                if self.stop_requested:
                    return

                try:
                    # Check if already transcribed
                    base_name = episode.filepath.stem
                    if base_name.endswith('_audio'):
                        base_name = base_name[:-6]
                    episode.transcript_path = self.transcripts_dir / f"{base_name}.txt"

                    if episode.transcript_path.exists() and episode.transcript_path.stat().st_size > 0:
                        self.log(f"Already transcribed: {base_name}", 'info')
                        episode.status = EpisodeStatus.TRANSCRIBED
                        episode.progress = 0  # Reset for next phase
                        self._update_episode_status(episode)
                        enrichment_pending.put(episode)
                        return

                    episode.status = EpisodeStatus.UPLOADING
                    episode.progress = 0  # Reset progress for upload phase
                    self._update_episode_status(episode)
                    self.log(f"Uploading: {episode.title}")

                    # Try to use audio-only version
                    upload_file = self._get_file_for_upload(episode)

                    # Upload file with progress tracking
                    audio_url = self._upload_file_with_progress(transcriber, upload_file, episode)

                    episode.status = EpisodeStatus.TRANSCRIBING
                    episode.progress = 0  # Reset for transcription phase
                    self._update_episode_status(episode)
                    self.log(f"Transcribing: {episode.title}")

                    # Request transcription
                    transcript_id = transcriber.request_transcription(audio_url)
                    episode.progress = 10
                    self._update_episode_status(episode)

                    # Wait for completion with progress updates
                    result = self._wait_for_transcription_with_progress(transcriber, transcript_id, episode)

                    # Save transcript
                    self._save_transcription(result, episode)

                    episode.status = EpisodeStatus.TRANSCRIBED
                    episode.progress = 0  # Reset for next phase
                    self.log(f"✓ Transcribed: {episode.title}", 'success')
                    enrichment_pending.put(episode)

                except Exception as e:
                    episode.status = EpisodeStatus.FAILED
                    episode.error = str(e)
                    self.log(f"✗ Transcription error: {episode.title} - {e}", 'error')

                self._update_episode_status(episode)
                self._update_overall_progress()

            def enrich_episode(episode: Episode):
                """Enrich transcript with speaker identification."""
                if self.stop_requested or not speaker_identifier:
                    episode.status = EpisodeStatus.COMPLETE
                    episode.progress = 100
                    with completed_lock:
                        completed_episodes.append(episode)
                    self._update_episode_status(episode)
                    self._update_overall_progress()
                    self._update_episodes_file(completed_episodes, completed_lock)
                    return

                try:
                    episode.status = EpisodeStatus.ENRICHING
                    episode.progress = 0  # Reset for enrichment phase
                    self._update_episode_status(episode)
                    self.log(f"Enriching: {episode.title}")

                    # Read transcript
                    episode.progress = 10
                    self._update_episode_status(episode)
                    with open(episode.transcript_path, 'r', encoding='utf-8') as f:
                        transcript_text = f.read()

                    # Analyze speakers
                    episode.progress = 30
                    self._update_episode_status(episode)
                    analysis = speaker_identifier.analyze_speakers(transcript_text, episode.title)
                    episode.speakers = analysis.get('speakers', {})
                    episode.progress = 70
                    self._update_episode_status(episode)

                    # Enrich transcript
                    enriched_text = speaker_identifier.enrich_transcript(
                        transcript_text=transcript_text,
                        speaker_mapping=episode.speakers,
                        include_original=False
                    )
                    episode.progress = 90
                    self._update_episode_status(episode)

                    # Save enriched transcript
                    episode.enriched_path = self.enriched_dir / episode.transcript_path.name
                    with open(episode.enriched_path, 'w', encoding='utf-8') as f:
                        f.write(enriched_text)

                    episode.status = EpisodeStatus.COMPLETE
                    episode.progress = 100
                    self.log(f"✓ Enriched: {episode.title}", 'success')

                    # Log identified speakers
                    for speaker_label, info in episode.speakers.items():
                        name = info.get('name', 'Unknown')
                        confidence = info.get('confidence', 'unknown')
                        self.log(f"  {speaker_label}: {name} [{confidence}]")

                except Exception as e:
                    episode.status = EpisodeStatus.COMPLETE  # Mark complete even if enrichment fails
                    self.log(f"⚠ Enrichment warning: {episode.title} - {e}", 'warning')

                with completed_lock:
                    completed_episodes.append(episode)

                self._update_episode_status(episode)
                self._update_overall_progress()
                self._update_episodes_file(completed_episodes, completed_lock)

            # Start download workers
            with ThreadPoolExecutor(max_workers=num_downloads) as download_pool:
                download_futures = {download_pool.submit(download_episode, ep): ep for ep in self.episodes}

                # Start transcription workers
                def transcription_worker():
                    while True:
                        if self.stop_requested:
                            break
                        try:
                            episode = transcription_pending.get(timeout=1)
                            transcribe_episode(episode)
                            transcription_pending.task_done()
                        except queue.Empty:
                            # Check if all downloads are done
                            if all(f.done() for f in download_futures) and transcription_pending.empty():
                                break
                        except Exception as e:
                            self.log(f"Transcription worker error: {e}", 'error')

                # Start enrichment workers
                def enrichment_worker():
                    while True:
                        if self.stop_requested:
                            break
                        try:
                            episode = enrichment_pending.get(timeout=1)
                            enrich_episode(episode)
                            enrichment_pending.task_done()
                        except queue.Empty:
                            # Check if all transcriptions are done
                            all_downloaded = all(f.done() for f in download_futures)
                            all_transcribed = transcription_pending.empty()
                            all_enriched = enrichment_pending.empty()

                            # Count completed
                            completed = sum(1 for ep in self.episodes if ep.status in
                                          [EpisodeStatus.COMPLETE, EpisodeStatus.FAILED, EpisodeStatus.SKIPPED])

                            if all_downloaded and all_transcribed and all_enriched and completed >= len(self.episodes):
                                break
                        except Exception as e:
                            self.log(f"Enrichment worker error: {e}", 'error')

                # Start worker threads
                transcription_threads = [
                    threading.Thread(target=transcription_worker, daemon=True)
                    for _ in range(num_transcriptions)
                ]
                enrichment_threads = [
                    threading.Thread(target=enrichment_worker, daemon=True)
                    for _ in range(num_transcriptions)
                ]

                for t in transcription_threads + enrichment_threads:
                    t.start()

                # Wait for downloads to complete
                for future in as_completed(download_futures):
                    pass

                # Wait for transcription and enrichment
                for t in transcription_threads + enrichment_threads:
                    t.join(timeout=300)  # 5 minute timeout per thread

            # Final summary
            completed = sum(1 for ep in self.episodes if ep.status == EpisodeStatus.COMPLETE)
            failed = sum(1 for ep in self.episodes if ep.status == EpisodeStatus.FAILED)

            self.log(f"\n{'='*50}", 'info')
            self.log(f"Pipeline Complete!", 'success')
            self.log(f"  Completed: {completed}/{len(self.episodes)}", 'success')
            if failed > 0:
                self.log(f"  Failed: {failed}", 'error')
            self.log(f"  Output: {self.target_dir_var.get()}", 'info')
            self.log(f"{'='*50}\n", 'info')

        except Exception as e:
            self.log(f"Pipeline error: {e}", 'error')
            logging.exception("Pipeline error")

        finally:
            self.is_processing = False
            self.root.after(0, self._processing_complete)

    def _processing_complete(self):
        """Called when processing is complete."""
        self.start_button.config(state=tk.NORMAL)
        self.stop_button.config(state=tk.DISABLED)
        self.status_indicator.config(text="● Complete", fg=self.colors['success'])

    def _download_file(self, episode: Episode) -> bool:
        """Download a file with progress tracking."""
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
            'Accept': 'audio/mpeg,audio/*;q=0.9,*/*;q=0.8',
        }

        try:
            response = requests.get(episode.media_url, stream=True, timeout=30, headers=headers)
            response.raise_for_status()

            total_size = int(response.headers.get('content-length', 0))
            downloaded = 0

            with open(episode.filepath, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if self.stop_requested:
                        return False
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size > 0:
                            episode.progress = (downloaded / total_size) * 100
                            self._update_episode_status(episode)

            return True

        except Exception as e:
            if episode.filepath and episode.filepath.exists():
                episode.filepath.unlink()
            raise

    def _get_file_for_upload(self, episode: Episode) -> Path:
        """Get the best file to use for upload (prefer audio-only if available)."""
        try:
            from transcribe_episodes import get_file_for_upload, PYDUB_AVAILABLE
            if PYDUB_AVAILABLE:
                return get_file_for_upload(episode.filepath, extract_audio=True)
        except ImportError:
            pass
        return episode.filepath

    def _upload_file_with_progress(self, transcriber, file_path: Path, episode: Episode) -> str:
        """Upload file to AssemblyAI with progress tracking."""
        upload_url = f'{transcriber.base_url}/upload'
        file_size = file_path.stat().st_size
        uploaded = 0
        start_time = time.time()

        def progress_callback(chunk_size):
            nonlocal uploaded
            uploaded += chunk_size
            if file_size > 0:
                progress = (uploaded / file_size) * 100
                episode.progress = progress
                self._update_episode_status(episode)

                # Log progress at milestones
                elapsed = time.time() - start_time
                uploaded_mb = uploaded / (1024 * 1024)
                if int(progress) in [25, 50, 75, 100] and int(progress) > int((uploaded - chunk_size) / file_size * 100):
                    self.log(f"  Upload: {progress:.0f}% ({uploaded_mb:.1f} MB) - {elapsed:.0f}s elapsed")

        # Create a generator that reads the file and reports progress
        def file_reader():
            chunk_size = 8192
            with open(file_path, 'rb') as f:
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    progress_callback(len(chunk))
                    yield chunk

        # Use requests with streaming upload
        response = transcriber.session.post(
            upload_url,
            headers={**transcriber.headers, 'Content-Type': 'application/octet-stream'},
            data=file_reader(),
            timeout=600  # 10 minute timeout for large files
        )
        response.raise_for_status()
        result = response.json()

        episode.progress = 100
        self._update_episode_status(episode)
        self.log(f"  Upload complete: {file_size / (1024 * 1024):.1f} MB in {time.time() - start_time:.0f}s", 'success')

        return result['upload_url']

    def _wait_for_transcription_with_progress(self, transcriber, transcript_id: str, episode: Episode):
        """Wait for transcription to complete with progress updates."""
        polling_url = f'{transcriber.base_url}/transcript/{transcript_id}'
        start_time = time.time()

        # Progress goes from 20% to 95% during transcription
        base_progress = 20
        max_progress = 95

        while True:
            if self.stop_requested:
                raise Exception("Stop requested")

            try:
                response = transcriber.session.get(polling_url, headers=transcriber.headers, timeout=30)
                response.raise_for_status()
                result = response.json()
                status = result['status']

                if status == 'completed':
                    episode.progress = 100
                    self._update_episode_status(episode)
                    return result
                elif status == 'error':
                    error_msg = result.get('error', 'Unknown error')
                    raise Exception(f'Transcription failed: {error_msg}')
                else:
                    # Update progress based on time elapsed (estimate)
                    elapsed = time.time() - start_time
                    # Assume typical transcription takes 2-5 minutes
                    # Progress increases logarithmically to give sense of movement
                    estimated_progress = min(max_progress, base_progress + (elapsed / 300) * (max_progress - base_progress))
                    episode.progress = estimated_progress
                    self._update_episode_status(episode)

                time.sleep(5)

            except Exception as e:
                if 'Stop requested' in str(e) or 'Transcription failed' in str(e):
                    raise
                self.log(f"Polling error (retrying): {e}", 'warning')
                time.sleep(10)

    def _save_transcription(self, result, episode: Episode):
        """Save transcription result."""
        # Format transcript with speakers
        lines = []
        lines.append('=' * 80)
        lines.append('TRANSCRIPT WITH SPEAKER DIARIZATION')
        lines.append('=' * 80)
        lines.append('')

        if 'utterances' in result and result['utterances']:
            current_speaker = None
            for utterance in result['utterances']:
                speaker = utterance['speaker']
                text = utterance['text']

                if speaker != current_speaker:
                    if current_speaker is not None:
                        lines.append('')
                    lines.append(f'[Speaker {speaker}]:')
                    current_speaker = speaker

                lines.append(f'{text}')
        else:
            lines.append('[No speaker diarization available]')
            lines.append('')
            lines.append(result.get('text', 'No transcript text available'))

        lines.append('')
        lines.append('=' * 80)

        # Save to file
        with open(episode.transcript_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

        # Also save JSON
        json_path = episode.transcript_path.with_suffix('.json')
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=2, ensure_ascii=False)

    def _load_existing_episodes_data(self, episodes_file: Path) -> Dict[str, Dict]:
        """Load existing episode data from episodes.txt file.

        Parses the structured text file and returns a dict keyed by episode title.

        Returns:
            Dict mapping episode title to episode data dict
        """
        if not episodes_file.exists():
            return {}

        existing_data = {}

        try:
            with open(episodes_file, 'r', encoding='utf-8') as f:
                content = f.read()

            # Parse episode sections
            import re

            # Find all episode blocks: "Episode N: Title" followed by data until next episode or end
            episode_pattern = r'Episode (\d+): (.+?)\n-{20,}\n(.*?)(?=\nEpisode \d+:|={40,}|$)'
            matches = re.findall(episode_pattern, content, re.DOTALL)

            for match in matches:
                ep_index = int(match[0])
                ep_title = match[1].strip()
                ep_content = match[2].strip()

                ep_data = {
                    'index': ep_index,
                    'title': ep_title,
                    'published': None,
                    'status': None,
                    'transcript': None,
                    'enriched': None,
                    'speakers': {},
                    'needs_enrichment': False
                }

                # Parse fields from content
                for line in ep_content.split('\n'):
                    line = line.strip()
                    if line.startswith('Published:'):
                        ep_data['published'] = line.replace('Published:', '').strip()
                    elif line.startswith('Status:'):
                        ep_data['status'] = line.replace('Status:', '').strip()
                    elif line.startswith('Transcript:'):
                        ep_data['transcript'] = line.replace('Transcript:', '').strip()
                    elif line.startswith('Enriched:'):
                        ep_data['enriched'] = line.replace('Enriched:', '').strip()
                    elif line.startswith('Speaker ') and ':' in line:
                        # Parse speaker line like "Speaker A: Name (Role) [confidence: high]"
                        speaker_match = re.match(r'(Speaker \w+): (.+?)(?:\s+\[confidence: (\w+)\])?$', line)
                        if speaker_match:
                            label = speaker_match.group(1)
                            name_role = speaker_match.group(2)
                            confidence = speaker_match.group(3) or 'unknown'

                            # Parse name and role
                            role_match = re.match(r'(.+?)\s*\((.+)\)$', name_role)
                            if role_match:
                                name = role_match.group(1).strip()
                                role = role_match.group(2).strip()
                            else:
                                name = name_role.strip()
                                role = ''

                            if name != 'UNIDENTIFIED':
                                ep_data['speakers'][label] = {
                                    'name': name,
                                    'role': role,
                                    'confidence': confidence,
                                    'evidence': []
                                }
                    elif '** NEEDS' in line:
                        ep_data['needs_enrichment'] = True

                # Use title as key for merging
                existing_data[ep_title] = ep_data

        except Exception as e:
            logging.warning(f'Could not parse existing episodes.txt: {e}')

        return existing_data

    def _update_episodes_file(self, completed_episodes: List[Episode], lock: threading.Lock):
        """Update the shared episodes.txt with speaker information.

        This file serves as:
        1. A summary of all processed episodes
        2. Cross-episode context for speaker identification
        3. Input for re-enrichment cycles (especially for unidentified speakers)

        ADDITIVE BEHAVIOR: Merges with existing data, new runs take precedence.
        """
        with self.episodes_file_lock:
            episodes_file = Path(self.target_dir_var.get()) / "episodes.txt"

            # Load existing episode data
            existing_data = self._load_existing_episodes_data(episodes_file)

            with lock:
                new_episodes = {ep.title: ep for ep in completed_episodes}

            # Merge: new data takes precedence, keep existing episodes not in current run
            all_episode_titles = set(existing_data.keys()) | set(new_episodes.keys())

            # Build merged episode list
            merged_episodes = []
            for title in all_episode_titles:
                if title in new_episodes:
                    # Use new data (takes precedence)
                    merged_episodes.append(new_episodes[title])
                else:
                    # Keep existing data - convert to pseudo-Episode for consistent handling
                    old = existing_data[title]
                    pseudo_ep = Episode(
                        index=old['index'],
                        title=old['title'],
                        url='',  # Not stored in episodes.txt
                        pub_date=datetime.strptime(old['published'], '%Y-%m-%d') if old.get('published') else None,
                    )
                    pseudo_ep.status = EpisodeStatus.COMPLETE if old.get('status') == 'COMPLETE' else EpisodeStatus.PENDING
                    pseudo_ep.speakers = old.get('speakers', {})
                    if old.get('transcript'):
                        pseudo_ep.transcript_path = Path(self.target_dir_var.get()) / 'transcriptions' / old['transcript']
                    if old.get('enriched'):
                        pseudo_ep.enriched_path = Path(self.target_dir_var.get()) / old['enriched']
                    merged_episodes.append(pseudo_ep)

            # Sort by index
            sorted_episodes = sorted(merged_episodes, key=lambda e: e.index)

            # Count statistics
            total_speakers_identified = 0
            total_speakers_unknown = 0
            episodes_needing_enrichment = []

            lines = []
            lines.append("=" * 80)
            lines.append("PODCAST EPISODES - PROCESSED BY RSS HOUND")
            lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"Total Episodes: {len(sorted_episodes)}")
            lines.append("=" * 80)
            lines.append("")

            # Summary section for cross-episode context
            lines.append("IDENTIFIED SPEAKERS ACROSS ALL EPISODES:")
            lines.append("-" * 40)

            # Collect all identified speakers across episodes
            all_speakers = {}  # name -> {roles, episodes, confidence}
            for ep in sorted_episodes:
                if ep.speakers:
                    for speaker_label, info in ep.speakers.items():
                        name = info.get('name', 'Unknown')
                        if name and name != 'Unknown':
                            if name not in all_speakers:
                                all_speakers[name] = {
                                    'roles': set(),
                                    'episodes': [],
                                    'confidences': []
                                }
                            role = info.get('role', '')
                            if role:
                                all_speakers[name]['roles'].add(role)
                            all_speakers[name]['episodes'].append(ep.title[:50])
                            all_speakers[name]['confidences'].append(info.get('confidence', 'unknown'))
                            total_speakers_identified += 1
                        else:
                            total_speakers_unknown += 1

            # Output identified speakers summary
            if all_speakers:
                for name, data in sorted(all_speakers.items()):
                    roles_str = ', '.join(data['roles']) if data['roles'] else 'No role identified'
                    episode_count = len(data['episodes'])
                    # Most common confidence
                    confidences = data['confidences']
                    high_conf = confidences.count('high')
                    med_conf = confidences.count('medium')
                    conf_str = 'high' if high_conf > med_conf else ('medium' if med_conf > 0 else 'low')

                    lines.append(f"  {name}")
                    lines.append(f"    Role: {roles_str}")
                    lines.append(f"    Appears in: {episode_count} episode(s) [confidence: {conf_str}]")
            else:
                lines.append("  (No speakers identified yet)")

            lines.append("")
            lines.append(f"Statistics: {total_speakers_identified} identified, {total_speakers_unknown} unknown")
            lines.append("")
            lines.append("=" * 80)
            lines.append("EPISODE DETAILS:")
            lines.append("=" * 80)
            lines.append("")

            for ep in sorted_episodes:
                lines.append(f"Episode {ep.index}: {ep.title}")
                lines.append("-" * 40)

                if ep.pub_date:
                    lines.append(f"  Published: {ep.pub_date.strftime('%Y-%m-%d')}")

                lines.append(f"  Status: {ep.status.name}")

                if ep.transcript_path and ep.transcript_path.exists():
                    lines.append(f"  Transcript: {ep.transcript_path.name}")

                if ep.enriched_path and ep.enriched_path.exists():
                    lines.append(f"  Enriched: {ep.enriched_path.name}")

                # Speaker identification details
                if ep.speakers:
                    identified_count = 0
                    unknown_count = 0
                    unknown_labels = []

                    lines.append("  Speakers:")
                    for speaker_label, info in ep.speakers.items():
                        name = info.get('name', 'Unknown')
                        role = info.get('role', '')
                        confidence = info.get('confidence', 'unknown')
                        evidence = info.get('evidence', [])

                        if name and name != 'Unknown':
                            identified_count += 1
                            role_str = f" ({role})" if role else ""
                            lines.append(f"    {speaker_label}: {name}{role_str} [confidence: {confidence}]")
                            # Include evidence for context
                            if evidence:
                                for ev in evidence[:2]:  # First 2 pieces of evidence
                                    lines.append(f"      - {ev[:100]}...")  # Truncate long evidence
                        else:
                            unknown_count += 1
                            unknown_labels.append(speaker_label)
                            lines.append(f"    {speaker_label}: UNIDENTIFIED [needs enrichment]")

                    # Flag episodes needing re-enrichment
                    if unknown_count > 0:
                        lines.append(f"  ** NEEDS RE-ENRICHMENT: {unknown_count} unidentified speaker(s): {', '.join(unknown_labels)}")
                        episodes_needing_enrichment.append((ep.index, ep.title, unknown_labels))
                else:
                    lines.append("  Speakers: (not yet analyzed)")
                    lines.append("  ** NEEDS ENRICHMENT: No speaker analysis performed")
                    episodes_needing_enrichment.append((ep.index, ep.title, ['all']))

                # Add error info if failed
                if ep.error:
                    lines.append(f"  Error: {ep.error}")

                lines.append("")

            # Add section for episodes needing enrichment
            if episodes_needing_enrichment:
                lines.append("=" * 80)
                lines.append("EPISODES REQUIRING RE-ENRICHMENT:")
                lines.append("=" * 80)
                lines.append("")
                lines.append("The following episodes have unidentified speakers and may benefit")
                lines.append("from another enrichment cycle with cross-episode context:")
                lines.append("")
                for idx, title, labels in episodes_needing_enrichment:
                    labels_str = ', '.join(labels) if labels != ['all'] else 'all speakers'
                    lines.append(f"  Episode {idx}: {title[:60]}...")
                    lines.append(f"    Unidentified: {labels_str}")
                lines.append("")
                lines.append("To re-enrich, use the cross-episode context above to help identify")
                lines.append("recurring hosts or guests based on other episodes.")
                lines.append("")

            with open(episodes_file, 'w', encoding='utf-8') as f:
                f.write('\n'.join(lines))

    def _sanitize_filename(self, filename: str, max_len: int = 200) -> str:
        """Sanitize filename for filesystem."""
        invalid_chars = '<>:"/\\|?*'
        for char in invalid_chars:
            filename = filename.replace(char, '_')
        if len(filename) > max_len:
            filename = filename[:max_len]
        return filename

    def _clear_all(self):
        """Clear all episodes and reset."""
        self.episodes.clear()
        for item in self.episode_tree.get_children():
            self.episode_tree.delete(item)
        self.episode_count_label.config(text="0 episodes")
        self.progress_var.set(0)
        self.progress_label.config(text="0%")

        # Clear log
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete(1.0, tk.END)
        self.log_text.config(state=tk.DISABLED)

        self.log("Cleared all data", 'info')

    def run(self):
        """Run the application."""
        self.root.mainloop()


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='RSS Hound - Integrated podcast downloader, transcriber, and enricher'
    )
    parser.add_argument('--debug', action='store_true', help='Enable debug logging')
    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    app = RSSHoundApp()
    app.run()


if __name__ == '__main__':
    main()

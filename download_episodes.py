#!/usr/bin/env python3
"""
Download podcast episodes from RSS feed.
"""

import feedparser
import requests
import os
from pathlib import Path
from urllib.parse import urlparse
import time
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from datetime import datetime, timedelta
from dateutil import parser as date_parser


def sanitize_filename(filename, max_len=200):
    """Remove or replace characters that are invalid in filenames and truncate if too long."""
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        filename = filename.replace(char, '_')
    # Truncate if too long, preserving a bit of space for the index and extension
    if len(filename) > max_len:
        filename = filename[:max_len]
    return filename


def download_file(url, filepath, verbose=True, episode_label=""):
    """Download a file from URL to filepath with progress indication."""
    # Headers to mimic a browser request
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Accept': 'audio/mpeg,audio/*;q=0.9,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept-Encoding': 'identity',
        'Referer': 'https://www.buzzsprout.com/',
    }

    try:
        response = requests.get(url, stream=True, timeout=30, headers=headers)
        response.raise_for_status()

        total_size = int(response.headers.get('content-length', 0))

        with open(filepath, 'wb') as f:
            if total_size == 0:
                f.write(response.content)
            else:
                downloaded = 0
                chunk_size = 8192
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if verbose:
                            percent = (downloaded / total_size) * 100
                            print(f'\r{episode_label}  Progress: {percent:.1f}%', end='', flush=True)
                if verbose:
                    print()  # New line after progress

        return True
    except Exception as e:
        if verbose:
            print(f'\n{episode_label}  Error downloading: {e}')
        return False


def filter_episodes_by_date(entries, start_date=None, end_date=None):
    """Filter episodes by publication date.

    Args:
        entries: List of feed entries
        start_date: datetime object for start of date range (inclusive)
        end_date: datetime object for end of date range (inclusive)

    Returns:
        Filtered list of entries
    """
    filtered = []
    skipped_no_date = 0

    for entry in entries:
        # Try to get publication date from various fields
        pub_date = None

        if hasattr(entry, 'published_parsed') and entry.published_parsed:
            # Convert time.struct_time to datetime
            pub_date = datetime(*entry.published_parsed[:6])
        elif hasattr(entry, 'published') and entry.published:
            try:
                pub_date = date_parser.parse(entry.published)
            except:
                pass
        elif hasattr(entry, 'updated_parsed') and entry.updated_parsed:
            pub_date = datetime(*entry.updated_parsed[:6])
        elif hasattr(entry, 'updated') and entry.updated:
            try:
                pub_date = date_parser.parse(entry.updated)
            except:
                pass

        if not pub_date:
            skipped_no_date += 1
            continue

        # Check if date is within range
        if start_date and pub_date < start_date:
            continue
        if end_date and pub_date > end_date:
            continue

        filtered.append(entry)

    if skipped_no_date > 0:
        print(f'Note: {skipped_no_date} episodes skipped (no publication date found)')

    return filtered


def process_single_episode(episode_data, download_dir, total_episodes, verbose=True, print_lock=None):
    """Process a single episode download (thread-safe)."""
    idx, entry = episode_data

    title = entry.get('title', f'Episode_{idx}')
    episode_label = f'[{idx}/{total_episodes}]' if not verbose else ''

    def safe_print(msg):
        """Thread-safe print with optional lock."""
        if print_lock:
            with print_lock:
                print(msg)
        else:
            print(msg)

    if verbose:
        safe_print(f'[{idx}/{total_episodes}] {title}')

    # Find the media enclosure (audio file)
    media_url = None
    if hasattr(entry, 'enclosures') and entry.enclosures:
        media_url = entry.enclosures[0].get('href') or entry.enclosures[0].get('url')
    elif hasattr(entry, 'links'):
        for link in entry.links:
            if link.get('type', '').startswith('audio/'):
                media_url = link.get('href')
                break

    if not media_url:
        if verbose:
            safe_print('  No media URL found. Skipping.\n')
        else:
            safe_print(f'{episode_label} {title}: No media URL found')
        return {'status': 'skipped', 'reason': 'no_url'}

    # Generate filename from URL or title
    parsed_url = urlparse(media_url)
    file_extension = os.path.splitext(parsed_url.path)[1]
    if not file_extension:
        file_extension = '.mp3'  # Default extension

    # Leave some room for the index (e.g., '001_') and the file extension
    safe_title = sanitize_filename(title, max_len=255 - len(file_extension) - 5)
    filename = f'{idx:03d}_{safe_title}{file_extension}'
    filepath = download_dir / filename

    # Skip if already downloaded
    if filepath.exists():
        if verbose:
            safe_print(f'  Already exists: {filename}')
            safe_print('')
        else:
            safe_print(f'{episode_label} {title}: Already exists')
        return {'status': 'skipped', 'reason': 'exists'}

    if verbose:
        safe_print(f'  Downloading to: {filename}')
    else:
        safe_print(f'{episode_label} {title}: Downloading...')

    success = download_file(media_url, filepath, verbose=verbose, episode_label=episode_label)

    if success:
        if verbose:
            safe_print(f'  ✓ Downloaded successfully\n')
        else:
            safe_print(f'{episode_label} {title}: ✓ Downloaded successfully')
        return {'status': 'success'}
    else:
        if verbose:
            safe_print(f'  ✗ Download failed\n')
        else:
            safe_print(f'{episode_label} {title}: ✗ Download failed')
        # Remove partial file if download failed
        if filepath.exists():
            filepath.unlink()
        return {'status': 'failed'}


def main():
    parser = argparse.ArgumentParser(
        description='Download podcast episodes from RSS feed.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Date filtering examples:
  # Download last 6 months (default)
  python download_episodes.py <RSS_URL>

  # Download last 30 days
  python download_episodes.py <RSS_URL> --last 30 --unit days

  # Download last 1 year
  python download_episodes.py <RSS_URL> --last 1 --unit years

  # Download specific date range
  python download_episodes.py <RSS_URL> --date-range 2024-01-01 2024-12-31

  # Download all episodes (no date filter)
  python download_episodes.py <RSS_URL> --all
        """
    )
    parser.add_argument('rss_url', help='RSS feed URL')
    parser.add_argument('--concurrent', type=int, default=5,
                        help='Number of concurrent downloads (default: 5, use 1 for sequential)')

    # Date filtering options
    date_group = parser.add_mutually_exclusive_group()
    date_group.add_argument('--date-range', nargs=2, metavar=('START', 'END'),
                            help='Download episodes within date range (format: YYYY-MM-DD)')
    date_group.add_argument('--last', type=int, metavar='N',
                            help='Download episodes from last N time units (default: 6 months)')
    date_group.add_argument('--all', action='store_true',
                            help='Download all episodes (no date filter)')

    parser.add_argument('--unit', choices=['days', 'months', 'years'], default='months',
                        help='Time unit for --last option (default: months)')

    args = parser.parse_args()

    rss_url = args.rss_url
    concurrent = args.concurrent

    # Determine date filtering
    start_date = None
    end_date = None

    if args.all:
        # No date filtering
        pass
    elif args.date_range:
        # Specific date range
        try:
            start_date = datetime.strptime(args.date_range[0], '%Y-%m-%d')
            end_date = datetime.strptime(args.date_range[1], '%Y-%m-%d')
            # Set end_date to end of day
            end_date = end_date.replace(hour=23, minute=59, second=59)
        except ValueError as e:
            print(f'Error parsing date range: {e}')
            print('Please use format: YYYY-MM-DD')
            return
    elif args.last:
        # Last N time units
        end_date = datetime.now()
        if args.unit == 'days':
            start_date = end_date - timedelta(days=args.last)
        elif args.unit == 'months':
            start_date = end_date - timedelta(days=args.last * 30)
        elif args.unit == 'years':
            start_date = end_date - timedelta(days=args.last * 365)
    else:
        # Default: last 6 months
        end_date = datetime.now()
        start_date = end_date - timedelta(days=6 * 30)

    # Download directory
    download_dir = Path('episodes')
    download_dir.mkdir(exist_ok=True)

    print(f'Fetching RSS feed from {rss_url}...')
    feed = feedparser.parse(rss_url)

    if not feed.entries:
        print('No episodes found in feed.')
        return

    total_in_feed = len(feed.entries)
    print(f'Found {total_in_feed} episodes in feed.')

    # Apply date filtering
    if start_date or end_date:
        if start_date and end_date:
            print(f'Filtering episodes from {start_date.strftime("%Y-%m-%d")} to {end_date.strftime("%Y-%m-%d")}...')
        elif start_date:
            print(f'Filtering episodes from {start_date.strftime("%Y-%m-%d")} onwards...')
        elif end_date:
            print(f'Filtering episodes up to {end_date.strftime("%Y-%m-%d")}...')

        filtered_entries = filter_episodes_by_date(feed.entries, start_date, end_date)
        print(f'After date filtering: {len(filtered_entries)} episodes to download.')
    else:
        print('No date filtering applied.')
        filtered_entries = feed.entries

    if not filtered_entries:
        print('No episodes match the date filter.')
        return

    total_episodes = len(filtered_entries)

    if concurrent > 1:
        print(f'Using {concurrent} concurrent downloads.\n')
    else:
        print('Using sequential downloads.\n')

    # Prepare episode data
    episode_list = [(idx, entry) for idx, entry in enumerate(filtered_entries, 1)]

    # Statistics tracking
    stats_lock = threading.Lock()
    stats = {'downloaded': 0, 'skipped': 0, 'failed': 0}

    # Determine verbose mode based on concurrent setting
    verbose = concurrent == 1
    print_lock = threading.Lock() if concurrent > 1 else None

    if concurrent == 1:
        # Sequential processing
        for episode_data in episode_list:
            result = process_single_episode(episode_data, download_dir, total_episodes, verbose=True)

            if result['status'] == 'success':
                stats['downloaded'] += 1
            elif result['status'] == 'skipped':
                stats['skipped'] += 1
            elif result['status'] == 'failed':
                stats['failed'] += 1

            # Be nice to the server
            time.sleep(1)
    else:
        # Concurrent processing
        with ThreadPoolExecutor(max_workers=concurrent) as executor:
            futures = {
                executor.submit(
                    process_single_episode,
                    episode_data,
                    download_dir,
                    total_episodes,
                    verbose=False,
                    print_lock=print_lock
                ): episode_data for episode_data in episode_list
            }

            for future in as_completed(futures):
                result = future.result()

                with stats_lock:
                    if result['status'] == 'success':
                        stats['downloaded'] += 1
                    elif result['status'] == 'skipped':
                        stats['skipped'] += 1
                    elif result['status'] == 'failed':
                        stats['failed'] += 1

    print('\n' + '=' * 50)
    print('Download Summary:')
    print(f'  Downloaded: {stats["downloaded"]}')
    print(f'  Skipped: {stats["skipped"]}')
    print(f'  Failed: {stats["failed"]}')
    print(f'  Total: {total_episodes}')
    print('=' * 50)


if __name__ == '__main__':
    main()

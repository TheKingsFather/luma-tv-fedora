"""Display metadata supplied by the library and installed providers."""
import math
import re
import time
from datetime import datetime
from hashlib import sha256


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result > 0 else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def progress(state):
    duration, offset = number(state.get('duration')), number(state.get('timeOffset'))
    if duration and offset:
        return 1 if offset >= .95 * duration else offset / duration
    return int(bool(number(state.get('flaggedWatched'))))


def formats(title):
    text = ' '.join(str(title.get(k, '')) for k in
                    ('quality', 'resolution', 'videoQuality', 'dynamicRange', 'hdr')).lower()
    tags = []
    if number(title.get('height')) >= 2160 or re.search(r'\b(4k|uhd|2160p|3840x2160)\b', text):
        tags.append('4K')
    if title.get('dolbyVision') is True or re.search(r'\b(dv|dolby[ ._-]?vision|dovi)\b', text):
        tags.append('Dolby Vision')
    elif title.get('hdr') is True or re.search(r'\b(hdr10|hdr|hlg)\b', text):
        tags.append('HDR')
    return ' · '.join(tags)


def library_rows(client):
    saved = client.library()
    watchlist = [item for item in saved if not any(number(item.get('state', {}).get(k))
                 for k in ('timeOffset', 'timesWatched', 'flaggedWatched', 'timeWatched'))]
    return [('Continue watching', client.library(True)), ('Watchlist', watchlist),
            ('Movies', [i for i in saved if i.get('type') == 'movie']),
            ('Series', [i for i in saved if i.get('type') == 'series']),
            ('Other', [i for i in saved if i.get('type') not in ('movie', 'series')])]


def trailer(title):
    sources = [title.get('trailers'), title.get('trailerStreams')]
    for entry in (item for group in sources if isinstance(group, list) for item in group):
        if isinstance(entry, dict):
            video = entry.get('ytId') or entry.get('source')
            if isinstance(video, str) and re.fullmatch(r'[\w-]{11}', video, re.ASCII):
                return 'https://www.youtube.com/watch?v=' + video


def channel_key(title):
    # Keep provider URLs, credentials and channel names out of preferences.
    return sha256(f"{title.get('type')}:{title.get('id',title.get('_id'))}".encode()).hexdigest()


def timestamp(item, *keys):
    for key in keys:
        value = item.get(key)
        stamp = number(value)
        if stamp >= 1e11:
            stamp /= 1000
        if 0 < stamp < 1e10:
            return stamp
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if parsed.tzinfo:
                    return parsed.timestamp()
            except (ValueError, OSError, OverflowError):
                pass
    return 0


def programme(channel, at=None):
    at = time.time() if at is None else at
    current = upcoming = ''
    latest, earliest = 0, float('inf')
    for data in (channel.get('epg'), channel):
        if not isinstance(data, dict):
            continue
        for field in ('now', 'current', 'next', 'epg', 'programmes', 'programs', 'schedule', 'videos'):
            records = data.get(field)
            for item in records if isinstance(records, list) else [records]:
                if not isinstance(item, dict):
                    continue
                name = item.get('title') or item.get('name')
                if not isinstance(name, str) or not name.strip():
                    continue
                start = timestamp(item, 'start', 'startTime', 'startAt', 'released')
                end = timestamp(item, 'end', 'stop', 'endTime', 'endAt')
                text = (datetime.fromtimestamp(start).strftime('%H:%M  ') if start else '') + name
                if start and start <= at < end and start > latest:
                    latest, current = start, text
                elif at < start < earliest:
                    earliest, upcoming = start, text
                elif not start and field in ('now', 'current') and not current:
                    current = text
                elif not start and field == 'next' and not upcoming:
                    upcoming = text
    return current, upcoming

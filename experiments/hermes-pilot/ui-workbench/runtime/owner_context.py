"""Read the locally configured owner profile, keeping it out of release source."""
import json
import os
import stat


def read_owner_profile(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > 4096):
                return {}
            value = json.loads(source.read(4097))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    profile = {}
    for key in ('location', 'interests', 'project_interests', 'computer'):
        text = value.get(key)
        if isinstance(text, str):
            text = ' '.join(text.split())
            if 0 < len(text) <= 240:
                profile[key] = text
    age = value.get('age_at_setup')
    date = value.get('profile_date')
    if type(age) is int and 0 < age < 125 and isinstance(date, str):
        from datetime import date as iso_date
        try:
            profile['age_reported'] = f'{age} in {iso_date.fromisoformat(date).isoformat()}'
        except ValueError:
            pass
    return profile

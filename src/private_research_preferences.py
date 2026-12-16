"""Read bounded, owner-only preferences from the ignored local research profile."""
from pathlib import Path
import os
import stat

from src.sec_association_receipt import _json_object


def read_private_preferences(project_root, filename):
    if filename not in {'operating_metrics.json', 'initial_companies.json', 'holding_disclosures.json'}:
        raise ValueError('Unknown private preference')
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open(Path(project_root).resolve(), flags | os.O_DIRECTORY)
    try:
        for name in ('data', 'local'):
            child = os.open(name, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        descriptor = os.open(filename, flags | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(descriptor, 'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('Invalid private preference file')
        raw = source.read(16385)
    if len(raw) > 16384:
        raise ValueError('Oversized private preference file')
    return _json_object(raw, 'Invalid private preference file')

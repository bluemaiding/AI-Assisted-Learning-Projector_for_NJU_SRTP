"""Line framing is independent of serial read boundaries and of the GUI."""
from dataclasses import dataclass, field
import json
import re

VERSION = 1
MAX_EVENT_BYTES = 64

@dataclass(frozen=True)
class Event:
    run: str
    seq: int
    t_us: int
    x: int
    y: int
    kind: int       # 0=idle, 1=move/hold, 2=down, 3=up
    confidence: int
    raw: str = field(default='', compare=False)

@dataclass(frozen=True)
class Response:
    request_id: int
    kind: str
    data: dict
    raw: str = field(default='', compare=False)

@dataclass(frozen=True)
class Noise:
    raw: str

@dataclass(frozen=True)
class Malformed:
    raw: str
    reason: str = ''


def parse_line(raw: bytes):
    text = raw.decode('ascii', errors='replace').rstrip('\r')
    if not text.startswith(('E,', 'R,')):
        return Noise(text)
    try:
        if '\ufffd' in text:
            raise ValueError('non-ASCII protocol data')
        if text.startswith('E,'):
            fields = text.split(',')
            if len(fields) != 9 or fields[1] != str(VERSION):
                raise ValueError('event field count or protocol version')
            _, _, run, seq, t, x, y, kind, conf = fields
            if not re.fullmatch('[0-9a-fA-F]{8}', run):
                raise ValueError('run must be 8 hexadecimal digits')
            values = [int(v) for v in (seq, t, x, y, kind, conf)]
            seq, t, x, y, kind, conf = values
            if not (1 <= seq <= 0xffffffff and 0 <= t <= 0xffffffffffffffff
                    and 0 <= x < 1024 and 0 <= y < 768 and kind in (0,1,2,3)
                    and 0 <= conf <= 100 and len(raw) + 1 <= MAX_EVENT_BYTES):
                raise ValueError('event out of range or too long')
            return Event(run.lower(), *values, raw=text)
        fields = text.split(',', 4)  # JSON itself may contain commas.
        if len(fields) != 5 or fields[1] != str(VERSION):
            raise ValueError('response version or field count')
        if fields[3] not in {'INFO','SELFTEST','START','STOP','STATUS','PONG','ERROR','BOOT'}:
            raise ValueError('unknown response type')
        rid = int(fields[2])
        if not 0 <= rid <= 0xffffffff:
            raise ValueError('invalid request id')
        payload = json.loads(fields[4])
        if not isinstance(payload, dict):
            raise ValueError('response JSON must be an object')
        return Response(rid, fields[3], payload, raw=text)
    except (ValueError, TypeError) as error:
        return Malformed(text, str(error))


class LineDecoder:
    """One oversized line => one error; discard until its terminating newline."""
    def __init__(self, max_line=1024):
        self.max_line = max_line
        self.buffer = bytearray()
        self.discard = False

    def feed(self, chunk: bytes):
        frames = []
        for b in chunk:
            if self.discard:
                if b == 10:
                    self.discard = False
                continue
            if b == 10:
                if self.buffer:
                    frames.append(parse_line(bytes(self.buffer)))
                self.buffer.clear()
            elif len(self.buffer) >= self.max_line:
                frames.append(Malformed(self.buffer.decode('ascii', 'replace'), 'line too long'))
                self.buffer.clear()
                self.discard = True
            else:
                self.buffer.append(b)
        return frames


def command(request_id: int, name: str, *args) -> bytes:
    if name not in {'INFO', 'SELFTEST', 'START', 'STOP', 'STATUS', 'PING'}:
        raise ValueError('unknown command')
    fields = ['C', str(VERSION), str(request_id), name, *map(str, args)]
    if any('\n' in s or '\r' in s or ',' in s for s in fields):
        raise ValueError('command argument cannot contain delimiter')
    return (','.join(fields) + '\n').encode('ascii')

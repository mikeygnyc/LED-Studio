"""Control Govee lights over the local network.
Set LAN Control to on in the device settings in Govee Home. Some models do not have this setting.
UDP port 4001 accepts discovery at 239.255.255.250 or at the address of one light.
Lights send replies to UDP port 4002. Only one application on a computer can listen there.
Send commands to UDP port 4003.
Govee documents discovery, power, brightness, whole-light color, and status requests.
The "razer" command sends frames with one color for each section, as in OpenRGB.
Set frame-by-frame mode, then send frames.
The light restores its previous display when the mode ends or approximately one minute after frames stop.
The commands do not change the device configuration or store data on the light.
"""
import base64
import json
import socket
import struct
import threading
import time

GROUP = "239.255.255.250"
SEARCH_PORT, ANSWER_PORT, COMMAND_PORT = 4001, 4002, 4003
# Maximum colors in one frame. A long frame can interrupt network access to a light.
# In December 2026, an H619C strip lost its network connection twice after a frame of 240 colors.
# It needed a hardware reset. A frame of 100 colors did not cause a failure in the test.
MOST = 100

_lock = threading.Lock()
_listener = None                                    # the one socket on the answer port, once it is needed
_waiting = []                                       # [(address or None, command, list to add answers to)]
_send = None


class GoveeError(Exception):
    pass


def _own_address():
    """Return the local network address of this computer. Do not send a packet."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))
        mine = probe.getsockname()[0]
        probe.close()
        return mine
    except OSError:
        return None


def _listen():
    """Open the receive socket once. Raise GoveeError if another application uses the port."""
    global _listener, _send
    with _lock:
        if _listener is not None:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Use exclusive access to the port.
            # If another program shares the port, it can receive replies that this program needs.
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("", ANSWER_PORT))
        except OSError:
            sock.close()
            raise GoveeError("Another program on this computer is already listening for Govee lights (port %d). Only one can at a time." % ANSWER_PORT)
        mine = _own_address()
        if mine:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(GROUP) + socket.inet_aton(mine))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(mine))
            except OSError:
                pass
        _listener = sock
        said("Listening for Govee lights' answers on port %d; this computer's address is %s" % (ANSWER_PORT, mine or "not known"))
        _send = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if mine:                                    # the search leaves by the home network, whatever else this machine is on
            try:
                _send.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(mine))
            except OSError:
                pass
        threading.Thread(target=_receive, daemon=True).start()


TRACE = None                                        # server.py puts the detailed log's writer here


def said(text):
    """Write a detailed log entry."""
    if TRACE:
        try:
            TRACE(text)
        except Exception:
            pass


def _packet_words(pt):
    """Describe a frame message in the log."""
    try:
        raw = base64.b64decode(str(pt or ""))
    except ValueError:
        return "?"
    if len(raw) >= 5 and raw[0] == 0xBB:
        kind = {0xB0: "a frame of %d sections" % (raw[5] if len(raw) > 5 else 0), 0xB1: "frame-by-frame mode %s" % ("on" if raw[4] else "off"),
                0xB2: "frame-by-frame mode is %s" % ("on" if raw[4] else "off")}.get(raw[3])
        if kind:
            return kind
    return "%d bytes" % len(raw)


def _receive():
    while True:
        try:
            data, sender = _listener.recvfrom(4096)
        except OSError:
            time.sleep(0.2)
            continue
        try:
            msg = json.loads(data.decode("utf-8", "replace")).get("msg", {})
            command, body = msg.get("cmd"), msg.get("data") or {}
        except Exception:                           # whatever arrived, it must never stop the listening
            continue
        if not isinstance(body, dict):
            continue
        said("Light %s answered %s: %s" % (sender[0], command, _packet_words(body.get("pt")) if command == "status" else json.dumps(body)[:240]))
        with _lock:
            for address, wanted, answers in _waiting:
                if wanted == command and address in (None, sender[0]):
                    answers.append((sender[0], body))


def _collect(address, command, send, seconds, first=True):
    """Call send() and collect replies until the timeout. If first is True, stop after the first reply.
    """
    _listen()
    answers = []
    entry = (address, command, answers)
    with _lock:
        _waiting.append(entry)
    try:
        end, sent = time.monotonic() + seconds, 0.0
        while time.monotonic() < end:
            if time.monotonic() - sent > 0.9:
                sent = time.monotonic()
                send()
            if first and answers:
                break
            time.sleep(0.05)
    finally:
        with _lock:
            _waiting.remove(entry)
    if not answers and address:
        said("Light %s gave no answer to %s in %s s" % (address, command, seconds))
    return answers


def command(ip, name, data=None):
    """Send one command to the light. Most commands have no reply."""
    _listen()
    said("Light %s is sent %s: %s" % (ip, name, _packet_words((data or {}).get("pt")) if name == "razer" else json.dumps(data or {})[:200]))
    try:
        _send.sendto(json.dumps({"msg": {"cmd": name, "data": data or {}}}).encode(), (ip, COMMAND_PORT))
    except OSError as e:
        said("Light %s could not be sent %s (%s: %s)" % (ip, name, e.__class__.__name__, e))
        raise GoveeError("That light cannot be reached (%s)." % e.__class__.__name__)


def search(seconds=3.0, also=()):
    """Find lights by discovery and directly query the addresses in also.
    Return a dictionary from address to {"sku", "id", "hard", "soft"}.
    """
    ask = json.dumps({"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}}).encode()

    def send():
        for target in [(GROUP, SEARCH_PORT)] + [(ip, SEARCH_PORT) for ip in also]:
            try:
                _send.sendto(ask, target)
            except OSError:
                pass
    found = {}
    for sender, d in _collect(None, "scan", send, seconds, first=False):
        found[sender] = {"sku": str(d.get("sku") or "")[:20], "id": str(d.get("device") or "")[:40],
                         "hard": str(d.get("wifiVersionHard") or "")[:20], "soft": str(d.get("wifiVersionSoft") or "")[:20]}
    said("Searched for Govee lights for %s s (also asked: %s): %s" % (seconds, ", ".join(also) or "nobody directly",
                                                                     "; ".join("%s is a %s" % (ip, f["sku"] or "light") for ip, f in sorted(found.items())) or "none answered"))
    return found


def how_set(ip, seconds=1.5):
    """Read {"on", "brightness", "color": (r, g, b)}, or return None if the light does not reply."""
    answers = _collect(ip, "devStatus", lambda: command(ip, "devStatus"), seconds)
    if not answers:
        return None
    d = answers[0][1]
    c = d.get("color") if isinstance(d.get("color"), dict) else {}
    try:
        return {"on": bool(int(d.get("onOff", 0))), "brightness": int(d.get("brightness", 100)),
                "color": (int(c.get("r", 0)), int(c.get("g", 0)), int(c.get("b", 0)))}
    except (TypeError, ValueError):
        return None


# Frame-by-frame section colors.

def _packet(kind, payload):
    body = bytes([0xBB]) + struct.pack(">H", len(payload)) + bytes([kind]) + payload
    check = 0
    for b in body:
        check ^= b
    return body + bytes([check])


LIVE_ON, LIVE_OFF = _packet(0xB1, b"\x01"), _packet(0xB1, b"\x00")


def frame(colors, blend=True, most=MOST):
    """Build one frame with red, green, and blue bytes for each section in order.
    Omit sections after MOST. Set blend to interpolate between adjacent colors.
    """
    count = min(len(colors) // 3, most, 255)             # `most` above MOST only for a light known to take that many
    return _packet(0xB0, bytes([1 if blend else 0, count]) + bytes(colors[:count * 3]))


def live_text(packet):
    """Build the command that contains the frame packet."""
    return json.dumps({"msg": {"cmd": "razer", "data": {"pt": base64.b64encode(packet).decode("ascii")}}}).encode()


def live(ip, on):
    command(ip, "razer", {"pt": base64.b64encode(LIVE_ON if on else LIVE_OFF).decode("ascii")})


def live_state(ip, seconds=1.2):
    """Return True or False if the light reports the frame-by-frame mode.
    Return None if the light is offline or does not support the status request.
    """
    answers = _collect(ip, "status", lambda: command(ip, "status"), seconds)
    for _, d in answers:
        try:
            raw = base64.b64decode(str(d.get("pt") or ""))
        except ValueError:
            continue
        if len(raw) == 6 and raw[0] == 0xBB and raw[3] == 0xB2:
            return bool(raw[4])
    return None


# Govee Home section color packets.
# Each packet has 20 bytes. The last byte is the XOR of the preceding bytes.
# The app sends packets through Bluetooth or Govee's servers with "ptReal".
# The light also accepts "ptReal" on the local network. It maps section numbers to LEDs.
# Version 7.8.01 of the app used two formats in December 2026.
# - Mask: 33 05 15 01 R G B 0 0 0 0 0 m0 m1 m2 m3.
#   m0 gives sections 0 to 7. m1 gives 8 to 15. m2 gives 16 to 23. m3 gives 24 to 31.
#   This is the SubModeColor format for earlier models and RGBIC strips.
# - List: group count, then 00 count R G B section section ... for each color.
#   Split the data into packets. Use A3 00 01 n 40 first, then A3 01 .. and A3 02 ... End with A3 FF ...
#   n is the packet count. This is the MultipleColorStripControllerV1 format for newer models.
# LED Studio uses these packets for wiring tests. Use frames for effect playback.
# Hardware behavior of these section packets is unconfirmed.

def _app_packet(body):
    body = bytes(body)[:19].ljust(19, bytes(1))
    check = 0
    for b in body:
        check ^= b
    return body + bytes([check])


def app_mask(rgb, sections):
    """Make a bit-mask packet that sets one color on the specified sections from 0 through 31."""
    mask = [0, 0, 0, 0]
    for i in sections:
        if not 0 <= i < 32:
            raise GoveeError("the mask way reaches sections 1 to 32 only")
        mask[i // 8] |= 1 << (i % 8)
    return _app_packet([0x33, 0x05, 0x15, 0x01, rgb[0] & 255, rgb[1] & 255, rgb[2] & 255, 0, 0, 0, 0, 0] + mask)


def app_list(groups):
    """Make section-list packets from groups of ((r, g, b), [section numbers])."""
    groups = [(rgb, list(where)) for rgb, where in groups if where]
    value = bytearray([len(groups)])
    for rgb, where in groups:
        if len(where) > 255 or any(not 0 <= i <= 255 for i in where):
            raise GoveeError("the list way reaches sections 1 to 256 only")
        value += bytes([0, len(where), rgb[0] & 255, rgb[1] & 255, rgb[2] & 255]) + bytes(where)
    first, rest = bytes(value[:14]), bytes(value[14:])
    chunks = [rest[i:i + 17] for i in range(0, len(rest), 17)]      # all but the last go out numbered; the last ends it
    middles, last = chunks[:-1], (chunks[-1] if chunks else b"")
    packets = [_app_packet(bytes([0xA3, 0x00, 0x01, len(middles) + 2, 0x40]) + first)]
    packets += [_app_packet(bytes([0xA3, i + 1]) + chunk) for i, chunk in enumerate(middles)]
    packets.append(_app_packet(bytes([0xA3, 0xFF]) + last))
    return packets


def app_data(packets):
    """Encode each packet in base64 for the "ptReal" command."""
    return {"command": [base64.b64encode(p).decode("ascii") for p in packets]}


def app_read(data):
    """Decode "ptReal" packets for the packet tests.
    Return ((r, g, b), [section numbers]) groups in input order. Omit packets in other formats.
    """
    out, value = [], None
    for text in (data or {}).get("command") or []:
        try:
            p = base64.b64decode(str(text))
        except ValueError:
            continue
        check = 0
        for b in p[:19]:
            check ^= b
        if len(p) != 20 or p[19] != check:
            continue
        if p[:4] == bytes([0x33, 0x05, 0x15, 0x01]):
            where = [i for i in range(32) if p[12 + i // 8] >> (i % 8) & 1]
            out.append(((p[4], p[5], p[6]), where))
        elif p[0] == 0xA3 and p[1] == 0x00 and p[4] == 0x40:
            value = bytearray(p[5:19])
        elif p[0] == 0xA3 and value is not None and p[1] != 0xFF:
            value += p[2:19]
        elif p[0] == 0xA3 and value is not None:
            value += p[2:19]
            at, many = 1, value[0]
            for _ in range(many):
                if at + 2 > len(value):
                    break
                kind, count = value[at], value[at + 1]
                if kind == 0 and at + 5 + count <= len(value):
                    out.append(((value[at + 2], value[at + 3], value[at + 4]), list(value[at + 5:at + 5 + count])))
                    at += 5 + count
                elif kind == 1 and at + 3 + count <= len(value):
                    at += 3 + count                         # a brightness for some sections: not kept
                else:
                    break
            value = None
    return out

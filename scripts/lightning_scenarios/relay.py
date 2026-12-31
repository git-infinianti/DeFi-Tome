"""A small Nostr relay for tests. It keeps events in memory and answers on this computer only."""
import base64
import hashlib
import json
import socketserver
import struct
import threading


class _Connection(socketserver.StreamRequestHandler):
    def handle(self):
        key = ''
        while line := self.rfile.readline().strip():
            name, _, value = line.decode().partition(':')
            if name.lower() == 'sec-websocket-key':
                key = value.strip()
        accept = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
        self.wfile.write(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                         b'Sec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
        self.wanted, self.lock = {}, threading.Lock()
        self.server.connections.append(self)
        try:
            while (message := self.read()) is not None:
                message = json.loads(message)
                if message[0] == 'REQ':
                    self.wanted[message[1]] = message[2:]
                for answer in self.server.answers(message):
                    self.write(json.dumps(answer).encode())
                if message[0] == 'EVENT':
                    self.server.pass_on(message[1])
        finally:
            self.server.connections.remove(self)

    def read(self):
        head = self.rfile.read(2)
        if len(head) < 2 or head[0] & 15 != 1:
            return None
        size = head[1] & 127
        if size == 126:
            size = struct.unpack('>H', self.rfile.read(2))[0]
        elif size == 127:
            size = struct.unpack('>Q', self.rfile.read(8))[0]
        mask = self.rfile.read(4)
        return bytes(byte ^ mask[place % 4] for place, byte in enumerate(self.rfile.read(size)))

    def write(self, data):
        size = len(data)
        head = bytes([size]) if size < 126 else b'\x7e' + struct.pack('>H', size) if size < 65536 \
            else b'\x7f' + struct.pack('>Q', size)
        with self.lock:
            self.wfile.write(b'\x81' + head + data)


class Relay(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), _Connection)
        self.events, self.connections = [], []
        self.url = f'ws://127.0.0.1:{self.server_address[1]}'
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def pass_on(self, event):
        """Tell whoever is still connected and asked for such events."""
        for one in list(self.connections):
            for name, filters in list(one.wanted.items()):
                if any(self.matches(event, wanted) for wanted in filters):
                    try:
                        one.write(json.dumps(['EVENT', name, event]).encode())
                    except OSError:
                        pass  # gone in the meantime

    def answers(self, message):
        if message[0] == 'EVENT':
            self.events.append(message[1])
            yield ['OK', message[1]['id'], True, '']
        elif message[0] == 'REQ':
            for event in reversed(self.events):
                if any(self.matches(event, wanted) for wanted in message[2:]):
                    yield ['EVENT', message[1], event]
            yield ['EOSE', message[1]]

    @staticmethod
    def matches(event, wanted):
        return (
            event['kind'] in wanted.get('kinds', [event['kind']])
            and event['pubkey'] in wanted.get('authors', [event['pubkey']])
            and event['created_at'] >= wanted.get('since', 0)
            and all(
                any(tag[0] == name[1:] and tag[1] in values for tag in event['tags'])
                for name, values in wanted.items() if name.startswith('#')
            )
        )

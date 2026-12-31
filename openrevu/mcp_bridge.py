"""The app side of the Claude connection: a token-protected server on 127.0.0.1, off until start() is called.

It runs in the GUI thread, so every request touches the document and the window from the thread that owns them.
The protocol and the connection file are described in mcp_server.py and docs/mcp.md."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import tempfile

from ._qt import QtCore, QtNetwork, QtWidgets as W, Signal
from ._util import replace_file
from .mcp_server import MAX_REPLY, MAX_REQUEST, client_name, connection_file, read_connection
from .mcp_tools import Pending, Refused, Tools
from .recovery import pid_alive

MAX_CONNECTIONS = 16
MAX_TOKEN_LINE = 256          # all that is read from a client that has not shown the token
IDLE_MS = 30000               # to send a whole request


def _no_constant(name):
    raise ValueError(f"{name} is not allowed")


class _Connection(QtCore.QObject):
    def __init__(self, bridge, sock):
        super().__init__(bridge)
        self.bridge, self.sock = bridge, sock
        self.buffer = bytearray()
        self.authorized = self.handled = False
        self.pending = None
        sock.setParent(self)
        sock.setReadBufferSize(MAX_REQUEST + 1)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=IDLE_MS)
        self.timer.timeout.connect(self.close)
        self.timer.start()
        sock.readyRead.connect(self._read)
        sock.disconnected.connect(self._gone)

    def _read(self):
        if self.handled:
            self.sock.readAll()
            return
        self.buffer += bytes(self.sock.read(MAX_REQUEST + 1 - len(self.buffer)))
        if not self.authorized:
            end = self.buffer.find(b"\n", 0, MAX_TOKEN_LINE)
            if end < 0:
                if len(self.buffer) >= MAX_TOKEN_LINE:
                    self.close()
                return
            if not hmac.compare_digest(bytes(self.buffer[:end]), self.bridge._token.encode("utf-8")):
                return self.reply(False, "wrong token")
            self.authorized = True
            del self.buffer[:end + 1]
        end = self.buffer.find(b"\n")
        if end < 0:
            if len(self.buffer) > MAX_REQUEST:
                self.reply(False, "the request is too large")
            return
        self.handled = True
        self.timer.stop()
        self.bridge._handle(self, bytes(self.buffer[:end]))

    def reply(self, ok, value):
        self.handled = True
        self.pending = None
        data = json.dumps({"ok": ok, "result" if ok else "error": value}, allow_nan=False, default=str)
        data = data.encode("utf-8") + b"\n"
        if len(data) > MAX_REPLY:
            data = b'{"ok": false, "error": "the reply is too large; ask for less"}\n'
        self.sock.write(data)
        self.sock.flush()
        self.sock.disconnectFromHost()

    def close(self):
        self.sock.abort()

    def _gone(self):
        self.timer.stop()
        if self.pending:                    # nobody is waiting for the search any more
            self.pending.cancel()
        self.bridge._connections.discard(self)
        self.deleteLater()


class McpBridge(QtCore.QObject):
    """McpBridge(window, host=None): start(), stop(), running. state_changed(bool) follows start/stop (also emitted with False
    when start fails); activity(str) is a short line for the status bar; served(str) names who was just answered."""
    state_changed = Signal(bool)
    activity = Signal(str)
    served = Signal(str)

    def __init__(self, window, host=None):
        super().__init__(window)
        self.window = window
        self.tools = Tools(window, host)
        self.error = ""
        self._server = None
        self._token = None
        self._file = None
        self._connections: set = set()
        app = W.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.stop)

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self) -> bool:
        """Listen and publish the connection file. False, with the reason in .error, if that is not possible."""
        if self.running:
            return True
        self.error = ""
        path = connection_file()
        if self._in_use():
            return self._fail("Another OpenRevu window already has the AI connection on. Turn it off there "
                              "first.")
        server = QtNetwork.QTcpServer(self)
        if not server.listen(QtNetwork.QHostAddress(QtNetwork.QHostAddress.LocalHost), 0):
            server.deleteLater()
            return self._fail(f"Cannot open a local connection: {server.errorString()}")
        token = secrets.token_urlsafe(32)
        tmp = None
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")     # created 0600
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"port": server.serverPort(), "token": token, "pid": os.getpid()}, f)
            replace_file(tmp, path)
        except OSError as e:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            server.close()
            server.deleteLater()
            return self._fail(f"Cannot write the connection file: {e}")
        self._server, self._token, self._file = server, token, path
        server.newConnection.connect(self._accept)
        self.activity.emit("AI connection is on.")
        self.state_changed.emit(True)
        return True

    def stop(self):
        """Stop listening and remove our own connection file."""
        if not self.running:
            return
        server, self._server = self._server, None
        server.close()
        server.deleteLater()
        self.tools.close()
        for conn in list(self._connections):
            conn.close()
        info = read_connection()
        if info and info["token"] == self._token:      # never remove another instance's file
            try:
                os.unlink(self._file)
            except OSError:
                pass
        self._token = self._file = None
        self.activity.emit("AI connection is off.")
        self.state_changed.emit(False)

    def _fail(self, message) -> bool:
        self.error = message
        self.activity.emit(message)
        self.state_changed.emit(False)
        return False

    @staticmethod
    def _in_use() -> bool:
        """Is a connection file there whose app is alive and listening? A stale one is replaced."""
        info = read_connection()
        if not info or not pid_alive(info["pid"]):
            return False
        try:
            socket.create_connection(("127.0.0.1", info["port"]), timeout=1).close()
        except OSError:
            return False
        return True

    def _accept(self):
        while self._server is not None and self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if len(self._connections) >= MAX_CONNECTIONS:
                sock.abort()
                sock.deleteLater()
                continue
            self._connections.add(_Connection(self, sock))

    def _handle(self, conn, line):
        """One authorized request. Nothing may escape: the app's excepthook would open a dialog."""
        method, who = None, "AI"
        try:
            try:
                request = json.loads(line.decode("utf-8"), parse_constant=_no_constant)
                method, params = request["method"], request.get("params", {})
                who = client_name(request.get("client"))
            except (ValueError, KeyError, TypeError, RecursionError):
                raise Refused("malformed request") from None
            self.tools.author = who
            result = self.tools.call(method, params)
            if isinstance(result, Pending):
                conn.pending = result

                def done(ok, value):
                    self.activity.emit(f"{who}: {method}" + ("" if ok else " failed"))
                    conn.reply(ok, value)

                result.done = done
                self.activity.emit(f"{who}: searching for symbols…")
                self.served.emit(who)
                return
            conn.reply(True, result)
            self.activity.emit(f"{who}: {method}")
            self.served.emit(who)
        except Refused as e:
            conn.reply(False, str(e))
        except Exception as e:  # noqa: BLE001 - every failure is an error reply, never a dialog
            conn.reply(False, f"{type(e).__name__}: {e}")

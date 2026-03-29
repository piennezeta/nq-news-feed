"""Tornado WebSocket server + static file handler for the frontend."""
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

import tornado.web
import tornado.websocket
import tornado.ioloop

from config import PORT, FRONTEND_DIR

logger = logging.getLogger(__name__)

# Global set of connected WebSocket clients
_clients: set["NewsWebSocketHandler"] = set()

# Queues shared with other modules
broadcast_queue: asyncio.Queue = asyncio.Queue()


def get_clients() -> set:
    return _clients


class NewsWebSocketHandler(tornado.websocket.WebSocketHandler):
    def check_origin(self, origin):
        return True  # Allow local connections

    def open(self):
        _clients.add(self)
        logger.info("WS client connected (total: %d)", len(_clients))
        # Send current history on connect
        asyncio.ensure_future(self._send_initial_data())

    async def _send_initial_data(self):
        import db
        loop = asyncio.get_event_loop()
        try:
            items = await loop.run_in_executor(None, lambda: db.get_recent_items(hours=8))
            # Send the 50 most recent classified items
            classified = [i for i in items if i["impact"] not in ("PENDING", "SKIP")][:50]
            for item in reversed(classified):  # oldest first so UI prepends in order
                self._safe_write({"type": "news_item", "data": item})
        except Exception as e:
            logger.error("Error sending initial data: %s", e)

    def on_message(self, message):
        try:
            msg = json.loads(message)
            msg_type = msg.get("type")
            if msg_type == "pong":
                return
            if msg_type == "get_history":
                hours = int(msg.get("hours", 8))
                asyncio.ensure_future(self._send_history(hours))
            if msg_type == "filter":
                pass  # Filtering is client-side only
        except Exception as e:
            logger.error("WS on_message error: %s", e)

    async def _send_history(self, hours: int):
        import db
        loop = asyncio.get_event_loop()
        try:
            items = await loop.run_in_executor(None, lambda: db.get_recent_items(hours=hours))
            classified = [i for i in items if i["impact"] not in ("PENDING", "SKIP")]
            self._safe_write({"type": "history", "data": classified, "hours": hours})
        except Exception as e:
            logger.error("Error sending history: %s", e)

    def on_close(self):
        _clients.discard(self)
        logger.info("WS client disconnected (total: %d)", len(_clients))

    def _safe_write(self, data: dict):
        try:
            if not self.ws_connection or self.ws_connection.is_closing():
                return
            self.write_message(json.dumps(data, default=str))
        except tornado.websocket.WebSocketClosedError:
            _clients.discard(self)
        except Exception as e:
            logger.error("WS write error: %s", e)


class HealthHandler(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"status": "ok", "clients": len(_clients)}))


def make_app() -> tornado.web.Application:
    frontend_path = str(FRONTEND_DIR)
    return tornado.web.Application(
        [
            (r"/ws", NewsWebSocketHandler),
            (r"/health", HealthHandler),
            (r"/(.*)", tornado.web.StaticFileHandler, {
                "path": frontend_path,
                "default_filename": "index.html",
            }),
        ],
        debug=False,
    )


async def broadcast_loop():
    """Drain the broadcast queue and fan out to all WS clients."""
    while True:
        try:
            item = await asyncio.wait_for(broadcast_queue.get(), timeout=1.0)
            dead = set()
            for client in list(_clients):
                try:
                    client._safe_write(item)
                except Exception:
                    dead.add(client)
            for c in dead:
                _clients.discard(c)
        except asyncio.TimeoutError:
            continue
        except Exception as e:
            logger.error("Broadcast loop error: %s", e)


async def ping_loop():
    """Send keepalive ping to all clients every 30 seconds."""
    while True:
        await asyncio.sleep(30)
        dead = set()
        for client in list(_clients):
            try:
                client._safe_write({"type": "ping"})
            except Exception:
                dead.add(client)
        for c in dead:
            _clients.discard(c)


def broadcast(data: dict):
    """Thread-safe way to queue a message for broadcast."""
    try:
        broadcast_queue.put_nowait(data)
    except asyncio.QueueFull:
        logger.warning("Broadcast queue full, dropping message")

from __future__ import annotations

import socket

import pytest


def test_create_connection_afvises():
    with pytest.raises(RuntimeError, match="Netværkskald er forbudt i tests"):
        socket.create_connection(("127.0.0.1", 80), timeout=0.01)


def test_socket_connect_afvises():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match="Netværkskald er forbudt i tests"):
            sock.connect(("127.0.0.1", 80))
    finally:
        sock.close()

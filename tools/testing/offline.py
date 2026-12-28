"""Guardia dei test: blocca rete esterna e browser, registra anche errori assorbiti.

Non è una sandbox di sicurezza: intercetta i trasporti usati dai provider del
progetto (socket Python, requests e curl_cffi). I test live usano un runner separato.
"""

from __future__ import annotations

import ipaddress
import socket
from contextlib import ExitStack
from unittest.mock import patch
from urllib.parse import urlsplit


class NetworkBlocked(AssertionError):
    pass


class OfflineGuard:
    def __init__(self, report_path=None):
        self.attempts: list[str] = []
        self.report_path = report_path
        self.stack = ExitStack()

    def deny(self, transport: str, host: str = ""):
        # Nessun URL completo: potrebbe contenere cookie/token nei parametri.
        message = f"Rete vietata nella suite offline: {transport} {host}"
        self.attempts.append(message)
        if self.report_path is not None:
            with open(self.report_path, "a", encoding="utf-8") as output:
                output.write(message + "\n")
        raise NetworkBlocked(message)

    @staticmethod
    def local(host):
        if host in (None, "localhost", b"localhost"):
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def __enter__(self):
        import requests
        from curl_cffi import Curl
        from selenium.webdriver.chromium.webdriver import ChromiumDriver
        from selenium.webdriver.remote.webdriver import WebDriver

        connect = socket.socket.connect
        connect_ex = socket.socket.connect_ex
        getaddrinfo = socket.getaddrinfo
        request = requests.Session.request

        def checked_connect(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and not self.local(
                address[0]
            ):
                self.deny("socket", str(address[0]))
            return connect(sock, address)

        def checked_connect_ex(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and not self.local(
                address[0]
            ):
                self.deny("socket", str(address[0]))
            return connect_ex(sock, address)

        def checked_dns(host, *args, **kwargs):
            if not self.local(host):
                self.deny("DNS", str(host))
            return getaddrinfo(host, *args, **kwargs)

        def checked_request(session, method, url, *args, **kwargs):
            host = urlsplit(url).hostname
            if not self.local(host):
                self.deny("requests", str(host))
            return request(session, method, url, *args, **kwargs)

        self.stack.enter_context(
            patch.object(socket.socket, "connect", checked_connect)
        )
        self.stack.enter_context(
            patch.object(socket.socket, "connect_ex", checked_connect_ex)
        )
        self.stack.enter_context(patch.object(socket, "getaddrinfo", checked_dns))
        self.stack.enter_context(
            patch.object(requests.Session, "request", checked_request)
        )
        self.stack.enter_context(
            patch.object(Curl, "perform", lambda *_: self.deny("curl_cffi"))
        )
        self.stack.enter_context(
            patch.object(
                ChromiumDriver,
                "__init__",
                lambda *_args, **_kwargs: self.deny("Selenium"),
            )
        )
        self.stack.enter_context(
            patch.object(
                WebDriver,
                "start_session",
                lambda *_args, **_kwargs: self.deny("Selenium"),
            )
        )
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)

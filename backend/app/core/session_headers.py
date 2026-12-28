"""Carry authentication headers through JSON, streaming and file responses."""


class SessionHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def authenticated_send(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                for name, value in scope.get("state", {}).get("session_headers", []):
                    if name == b"set-cookie":
                        # An explicit cookie (including deletion) takes precedence.
                        cookie = value.split(b"=", 1)[0].strip()
                        exists = any(
                            key.lower() == name
                            and current.split(b"=", 1)[0].strip() == cookie
                            for key, current in headers
                        )
                    else:
                        exists = any(key.lower() == name for key, _ in headers)
                    if not exists:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, authenticated_send)

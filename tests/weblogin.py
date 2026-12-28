"""Log a test's client in to the web pages without the PIN (scrypt is slow on purpose)."""

import time

from oarlink import web


def log_in(server, client, token="a-test-login", ends=None):
    server._logins[web.token_hash(token)] = ends or time.time() + web.LOGIN_S
    client.session.cookie_jar.update_cookies({web.COOKIE: token})

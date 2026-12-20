"""Bumble virtual links for the tests."""

import asyncio

from bumble import core
from bumble.link import LocalLink


class SetsLink(LocalLink):
    """Bumble's virtual link sends from the controller's one random address; a real radio sends
    from the address of the advertising set the connection came in on. Do the latter."""

    def send_acl_data(self, sender_controller, destination_address, transport, data):
        connection = sender_controller.le_connections.get(destination_address)
        own = getattr(connection, "self_address", None)
        if transport != core.PhysicalTransport.LE or own is None:
            return super().send_acl_data(sender_controller, destination_address, transport, data)
        destination = self.find_le_controller(destination_address)
        if destination is not None:
            asyncio.get_running_loop().call_soon(lambda: destination.on_link_acl_data(own, transport, data))
        return None

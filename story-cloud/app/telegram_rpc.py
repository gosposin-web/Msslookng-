"""Preserve query-specific response decoding inside Telethon's no-update wrapper.

Telethon 1.45 wraps every RPC when receive_updates=False. Its generated generic
wrapper inherits the TLObject decoder, which cannot read bare Vector<int> replies
such as stories.readStories. Keep the quiet transport and the exact wire request;
only delegate decoding back to the query that defines the response schema.
"""
import logging

from telethon import functions
from telethon.tl.tlobject import TLRequest


def _query_result(self, reader):
    return self.query.read_result(reader)


def preserve_no_updates_decoder():
    wrapper = functions.InvokeWithoutUpdatesRequest
    if wrapper.read_result is _query_result:
        return True
    # Respect an SDK-native decoder if a future pinned dependency supplies one.
    if wrapper.read_result is not TLRequest.read_result:
        return False
    wrapper.read_result = _query_result
    logging.getLogger('story_cloud.rpc').warning(
        'telegram_no_updates_decoder enabled=true wire_changed=false updates_enabled=false')
    return True

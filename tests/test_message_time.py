"""When a received message was sent (XEP-0203), without a server."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from slixmpp import Message

from jaba_da_hat.backend.xmpp import _make_client_class, _sent_at
from jaba_da_hat.config import Settings

TYPED, STORED = "2026-12-28T08:00:00Z", "2026-12-28T10:00:00Z"


def ts(stamp):
    return datetime.fromisoformat(stamp).timestamp()


def delay(stamp):
    return f'<delay xmlns="urn:xmpp:delay" stamp="{stamp}"/>'


def message(inner):
    return (f'<message xmlns="jabber:client" from="alice@example.org/a" to="me@example.org" type="chat">'
            f"<body>hi</body>{inner}</message>")


def test_earliest_delay_wins():
    def sent_at(inner):
        return _sent_at(SimpleNamespace(xml=ET.fromstring(message(inner))))

    assert sent_at("") == 0.0
    assert sent_at(delay(STORED)) == ts(STORED)
    assert sent_at(delay(TYPED) + delay(STORED)) == sent_at(delay(STORED) + delay(TYPED)) == ts(TYPED)
    assert sent_at(delay("nonsense")) == 0.0


def test_carbon_and_archive_times(isolated_home):
    got = []

    async def run():
        backend = SimpleNamespace(messageReceived="received", _seen_archive_ids=set(),
                                  _emit=lambda _signal, *args: got.append(args))
        c = _make_client_class()(backend, Settings(jid="me@example.org", password="x"), None)

        def forwarded(inner):
            return f'<forwarded xmlns="urn:xmpp:forward:0">{delay(STORED)}{message(inner)}</forwarded>'

        for inner in ("", delay(TYPED)):
            carbon = f'<received xmlns="urn:xmpp:carbons:2">{forwarded(inner)}</received>'
            c._on_carbon_received(Message(c, ET.fromstring(message(carbon))))
            await asyncio.sleep(0.05)
        await c._process(Message(c, ET.fromstring(message(delay(TYPED)))), archive_id="1", sent_at=ts(STORED))

    asyncio.run(run())
    assert [a[3] for a in got] == [ts(STORED), ts(TYPED), ts(TYPED)]

import asyncio

import pytest

from stream_filter.server.pairing import PairingManager


def test_pairing_token_can_only_be_redeemed_once():
    manager = PairingManager()
    invitation = manager.issue("http://192.168.1.20:8300")
    assert invitation["url"].startswith("http://192.168.1.20:8300/pair#token=")
    assert invitation["expires_in"] == 300
    credential = manager.redeem(invitation["token"])
    assert manager.valid(credential)
    with pytest.raises(ValueError, match="无效或过期"):
        manager.redeem(invitation["token"])


async def test_expired_invitation_is_rejected_using_real_elapsed_time():
    manager = PairingManager(token_ttl_s=0.01)
    invitation = manager.issue("http://192.168.1.20:8300")
    await asyncio.sleep(0.02)
    with pytest.raises(ValueError, match="无效或过期"):
        manager.redeem(invitation["token"])


async def test_device_session_expires_and_can_be_revoked():
    manager = PairingManager(session_ttl_s=0.01)
    credential = manager.redeem(manager.issue("http://192.168.1.20:8300")["token"])
    await asyncio.sleep(0.02)
    assert not manager.valid(credential)
    assert not manager.valid(None)
    assert not manager.valid("unknown-device")

    manager = PairingManager()
    credential = manager.redeem(manager.issue("http://192.168.1.20:8300")["token"])
    manager.revoke(credential)
    assert not manager.valid(credential)


def test_new_invitation_replaces_old_and_revocation_clears_all_devices():
    manager = PairingManager()
    first = manager.issue("http://192.168.1.20:8300")["token"]
    second = manager.issue("http://192.168.1.20:8300")["token"]
    assert first != second
    with pytest.raises(ValueError, match="无效或过期"):
        manager.redeem(first)
    credential = manager.redeem(second)
    pending = manager.issue("http://192.168.1.20:8300")["token"]
    manager.revoke_all()
    assert not manager.valid(credential)
    with pytest.raises(ValueError, match="无效或过期"):
        manager.redeem(pending)


@pytest.mark.parametrize(
    "address",
    [
        "https://example.com:8300",
        "http://8.8.8.8:8300",
        "file:///etc/passwd",
        "http://192.168.1.20",
        "http://192.168.1.20:8300/api/state",
        "http://user:password@192.168.1.20:8300",
        "http://192.168.1.20:8300?token=abc",
    ],
)
def test_pairing_url_rejects_non_lan_or_ambiguous_addresses(address):
    with pytest.raises(ValueError):
        PairingManager().issue(address)

"""对时：算电脑的时钟差多少、挑来回最快的授时服务器、都没问到时页面照样有数。"""

import pytest
from fastapi.testclient import TestClient

from tradeledger import clock
from tradeledger.server import create_app


def reply(sent: bytes, t2: float, t3: float, first: int = 0x24, stratum: int = 1) -> bytes:
    return bytes([first, stratum]) + bytes(22) + sent[40:48] + clock.to_ntp(t2) + clock.to_ntp(t3)


def test_offset_and_delay():
    # 电脑 100.0 发出，服务器 102.05 收到、102.06 回，电脑 100.11 收到：来回 0.1 秒，电脑慢 2 秒
    sent = clock.request(100.0)
    offset, delay = clock.parse(reply(sent, 102.05, 102.06), sent, 100.0, 100.11)
    assert offset == pytest.approx(2.0, abs=1e-6) and delay == pytest.approx(0.1, abs=1e-6)
    # 电脑快的话是负的
    offset, _ = clock.parse(reply(sent, 97.05, 97.06), sent, 100.0, 100.11)
    assert offset == pytest.approx(-3.0, abs=1e-6)


def test_rejects_wrong_or_unsynced_reply():
    sent = clock.request(100.0)
    with pytest.raises(clock.ClockError):  # 不是这次问的
        clock.parse(reply(clock.request(99.0), 100.05, 100.06), sent, 100.0, 100.1)
    with pytest.raises(clock.ClockError):  # 服务器自己的钟没对好
        clock.parse(reply(sent, 100.05, 100.06, stratum=0), sent, 100.0, 100.1)
    with pytest.raises(clock.ClockError):
        clock.parse(reply(sent, 100.05, 100.06, first=0xE4), sent, 100.0, 100.1)
    with pytest.raises(clock.ClockError):
        clock.parse(b"\x24", sent, 100.0, 100.1)


def test_sync_picks_fastest_and_skips_failures():
    answers = {"ntp.ntsc.ac.cn": (0.5, 0.3), "ntp.aliyun.com": (0.02, 0.05), "time.apple.com": (1.2, 1.5)}

    def ask(host):
        if host not in answers:
            raise OSError("timed out")
        return answers[host]

    r = clock.sync(ask)
    assert r == {"offset_ms": 20, "delay_ms": 50, "server": "ntp.aliyun.com", "name": "阿里云"}


def test_sync_all_failed():
    def ask(host):
        raise OSError("timed out")

    with pytest.raises(clock.ClockError):
        clock.sync(ask)


def test_clock_endpoint(tmp_path):
    def client(ask):
        return TestClient(create_app(tmp_path / "t.db", static_dir=None, ask_clock=ask), base_url="http://127.0.0.1:8100")

    r = client(lambda host: (-0.25, 0.04)).get("/api/clock")
    assert r.status_code == 200 and r.json()["offset_ms"] == -250 and r.json()["name"] == "国家授时中心"

    def down(host):
        raise OSError("timed out")

    r = client(down).get("/api/clock")
    assert r.status_code == 200 and r.json() == {"error": "授时服务器都没连上"}

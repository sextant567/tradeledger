"""对时：问几个常用的授时服务器（NTP），算出电脑的时钟差多少，页面右上角的时钟按它走。

几个一起问，挑来回最快的那个：来回越快越准，误差不超过来回的一半。只发一个 48 字节的包，里面只有发出的时间。
"""

from __future__ import annotations

import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Callable

# (地址, 叫什么)
SERVERS = [
    ("ntp.ntsc.ac.cn", "国家授时中心"),
    ("ntp.aliyun.com", "阿里云"),
    ("time.apple.com", "苹果"),
    ("time.google.com", "谷歌"),
]
TIMEOUT = 2.0
NTP_EPOCH = 2208988800  # NTP 从 1900 年算，Unix 从 1970 年算，差这么多秒


class ClockError(Exception):
    """授时服务器没问到，或者回的不对。"""


def to_ntp(t: float) -> bytes:
    sec = int(t)
    return struct.pack("!II", sec + NTP_EPOCH, int((t - sec) * 2**32))


def from_ntp(b: bytes) -> float:
    sec, frac = struct.unpack("!II", b)
    return sec - NTP_EPOCH + frac / 2**32


def request(t1: float) -> bytes:
    # 第一个字节：版本 4、客户端；最后 8 个字节是发出的时间，服务器原样写回来，对上了才认
    return b"\x23" + bytes(39) + to_ntp(t1)


def parse(packet: bytes, sent: bytes, t1: float, t4: float) -> tuple[float, float]:
    """返回 (电脑慢多少秒, 来回用了多少秒)；电脑快的话前一个是负的。t1 是发出的时间，t4 是收到的时间（都是电脑的时钟）。"""
    if len(packet) < 48 or packet[24:32] != sent[40:48]:
        raise ClockError("回的不是这次问的")
    if packet[1] == 0 or packet[0] & 0xC0 == 0xC0:
        raise ClockError("服务器说它的钟没对好")
    t2, t3 = from_ntp(packet[32:40]), from_ntp(packet[40:48])
    return ((t2 - t1) + (t3 - t4)) / 2, (t4 - t1) - (t3 - t2)


def ask(host: str, timeout: float = TIMEOUT) -> tuple[float, float]:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t1 = time.time()
        sent = request(t1)
        s.sendto(sent, (host, 123))
        packet = s.recv(1024)
        t4 = time.time()
    return parse(packet, sent, t1, t4)


def sync(ask: Callable[[str], tuple[float, float]] = ask) -> dict:
    """几个一起问，挑来回最快的。返回 offset_ms（电脑慢多少毫秒）、delay_ms（来回）、server、name；一个都没问到抛 ClockError。"""
    pool = ThreadPoolExecutor(len(SERVERS))
    futures = [pool.submit(ask, host) for host, _ in SERVERS]
    wait(futures, timeout=TIMEOUT + 1)
    pool.shutdown(wait=False, cancel_futures=True)
    best = None
    for (host, name), f in zip(SERVERS, futures):
        if not f.done() or f.cancelled() or f.exception():
            continue
        offset, delay = f.result()
        if delay >= 0 and (best is None or delay < best["delay"]):
            best = {"offset": offset, "delay": delay, "server": host, "name": name}
    if best is None:
        raise ClockError("授时服务器都没连上")
    return {"offset_ms": round(best["offset"] * 1000), "delay_ms": round(best["delay"] * 1000),
            "server": best["server"], "name": best["name"]}

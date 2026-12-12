"""状态仓库：版本号单调递增、并发发布不丢版本。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from backend.app.store import StateStore


def test_version_increments_on_publish():
    store = StateStore()
    assert store.version == 0
    assert store.publish({"seats": []})["version"] == 1
    assert store.publish({"seats": []})["version"] == 2
    assert store.version == 2


def test_get_returns_snapshot():
    store = StateStore()
    store.publish({"seats": [{"id": "A1"}], "stats": {"total": 1}})
    snap = store.get()
    assert snap["version"] == 1
    assert snap["seats"] == [{"id": "A1"}]


def test_concurrent_publish_does_not_lose_versions():
    store = StateStore()

    def publish(_: int) -> int:
        return store.publish({"seats": []})["version"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        versions = list(pool.map(publish, range(100)))

    assert sorted(versions) == list(range(1, 101))
    assert store.version == 100

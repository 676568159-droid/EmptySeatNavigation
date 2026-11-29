"""对外 API 的数据模型（同时用于自动生成 OpenAPI 文档）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ImageSize(BaseModel):
    width: int = 1920
    height: int = 1080


class SeatLayout(BaseModel):
    id: str
    label: str | None = None
    zone: str | None = None
    polygon: list[list[float]] = Field(default_factory=list, description="[[x, y], ...] 画面像素坐标")
    center: list[float] = Field(default_factory=list)


class Layout(BaseModel):
    cameraId: str = "canteen-01"
    image: ImageSize = ImageSize()
    seats: list[SeatLayout] = Field(default_factory=list)


class SeatState(BaseModel):
    id: str
    occupied: bool
    confidence: float = 0.0
    since: float = 0.0
    personId: int | None = None


class Stats(BaseModel):
    total: int = 0
    occupied: int = 0
    free: int = 0
    occupancyRate: float = 0.0


class Snapshot(BaseModel):
    ts: float
    version: int = 0
    cameraId: str = ""
    source: str = "mock"
    stats: Stats = Stats()
    seats: list[SeatState] = Field(default_factory=list)

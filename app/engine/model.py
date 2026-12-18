"""도안(Pattern)과 개인 작업일지(WorkLog)의 데이터 모델.

모든 외부 입력은 이 pydantic 모델을 통과해야 엔진에 들어온다.
- 숫자 범위, 길이, 개수 상한으로 자원 고갈(DoS)을 막는다.
- 자유 텍스트는 nh3 로 HTML 을 전부 제거한다(저장형 XSS 차단).
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

import nh3
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ROW = 2000
MAX_STITCHES = 2000
SIZE_LABEL = r"^[A-Za-z0-9가-힣._-]{1,16}$"
ID_LABEL = r"^[a-z0-9][a-z0-9._-]{0,63}$"


def clean_text(value: str | None, max_len: int = 500) -> str | None:
    """HTML 태그·속성을 모두 제거하고 길이를 제한한다."""
    if value is None:
        return None
    cleaned = nh3.clean(value, tags=set(), attributes={}).strip()
    return cleaned[:max_len]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


SizeMap = dict[str, int]


class Gauge(Strict):
    stitches_per_10cm: float = Field(gt=0, le=80)
    rows_per_10cm: float = Field(gt=0, le=120)


class Rule(Strict):
    """단순 증감 코 규칙 (평면뜨기).

    op = inc : 해당 단마다 value 코 늘리기
    op = dec : 해당 단마다 value 코 줄이기
    op = to  : 해당 단에서 '균등하게 value 코가 되도록' 맞추기 (목표형 규칙)
    value 는 모든 사이즈 공통 정수이거나 {사이즈: 정수} 매핑이다.
    sizes 가 비어 있으면 value 에 등장하는(또는 전체) 사이즈에 적용된다.
    """

    id: str = Field(pattern=ID_LABEL)
    start_row: int = Field(ge=1, le=MAX_ROW)
    end_row: int | None = Field(default=None, ge=1, le=MAX_ROW)
    every: int = Field(default=1, ge=1, le=MAX_ROW)
    op: Literal["inc", "dec", "to"]
    value: int | SizeMap
    sizes: list[str] = Field(default_factory=list, max_length=12)
    note: str | None = Field(default=None, max_length=500)

    _clean_note = field_validator("note")(lambda cls, v: clean_text(v))

    @field_validator("sizes")
    @classmethod
    def _sizes(cls, v: list[str]) -> list[str]:
        import re

        for s in v:
            if not re.match(SIZE_LABEL, s):
                raise ValueError("invalid size label")
        return v

    @field_validator("value")
    @classmethod
    def _value(cls, v: int | SizeMap) -> int | SizeMap:
        vals = v.values() if isinstance(v, dict) else [v]
        if isinstance(v, dict) and len(v) > 12:
            raise ValueError("too many sizes")
        for x in vals:
            if not 0 <= x <= MAX_STITCHES:
                raise ValueError("value out of range")
        return v

    @model_validator(mode="after")
    def _range(self) -> "Rule":
        if self.end_row is not None and self.end_row < self.start_row:
            raise ValueError("end_row < start_row")
        return self

    def rows(self) -> range:
        return range(self.start_row, (self.end_row or self.start_row) + 1, self.every)

    def value_for(self, size: str) -> int | None:
        if self.sizes and size not in self.sizes:
            return None
        if isinstance(self.value, dict):
            return self.value.get(size)
        return self.value


class Piece(Strict):
    piece_id: str = Field(pattern=ID_LABEL)
    name: str = Field(min_length=1, max_length=60)
    cast_on: SizeMap
    total_rows: SizeMap
    rules: list[Rule] = Field(default_factory=list, max_length=500)

    _clean_name = field_validator("name")(lambda cls, v: clean_text(v, 60))


class Pattern(Strict):
    pattern_id: str = Field(pattern=ID_LABEL)
    title: str = Field(min_length=1, max_length=120)
    designer: str = Field(min_length=1, max_length=80)
    version: str = Field(pattern=r"^[0-9A-Za-z._-]{1,20}$")
    construction: Literal["flat"] = "flat"
    sizes: list[str] = Field(min_length=1, max_length=12)
    gauge: Gauge
    pieces: list[Piece] = Field(min_length=1, max_length=12)
    changelog: str | None = Field(default=None, max_length=2000)

    _clean_title = field_validator("title")(lambda cls, v: clean_text(v, 120))
    _clean_designer = field_validator("designer")(lambda cls, v: clean_text(v, 80))
    _clean_log = field_validator("changelog")(lambda cls, v: clean_text(v, 2000))

    @model_validator(mode="after")
    def _consistency(self) -> "Pattern":
        import re

        for s in self.sizes:
            if not re.match(SIZE_LABEL, s):
                raise ValueError("invalid size label")
        for p in self.pieces:
            for s in self.sizes:
                if s not in p.cast_on or s not in p.total_rows:
                    raise ValueError(f"piece {p.piece_id} missing size {s}")
                if not 1 <= p.total_rows[s] <= MAX_ROW or not 0 < p.cast_on[s] <= MAX_STITCHES:
                    raise ValueError("cast_on/total_rows out of range")
        return self

    def piece(self, piece_id: str) -> Piece | None:
        return next((p for p in self.pieces if p.piece_id == piece_id), None)

    def content_hash(self) -> str:
        """실제 지시 내용만으로 만든 해시. 사이즈별로 펼친 단별 지시를 기준으로 하므로
        파일명·버전 문자열·메모·규칙 표현 방식(모든 사이즈 공통 숫자 vs 사이즈별 숫자)이 달라도
        실제 지시가 같으면 같은 수정본으로 판단한다(동일 수정본 재수신 차단, 사진으로 다시 온 경우 포함)."""
        pieces = []
        for p in sorted(self.pieces, key=lambda x: x.piece_id):
            per_size = {}
            for size in sorted(self.sizes):
                rows: dict[str, list] = {}
                for r in p.rules:
                    v = r.value_for(size)
                    if v is None:
                        continue
                    for row in r.rows():
                        if row <= p.total_rows[size]:
                            rows.setdefault(str(row), []).append([r.op, v])
                per_size[size] = {"cast_on": p.cast_on[size], "total_rows": p.total_rows[size],
                                  "rows": {k: sorted(v) for k, v in sorted(rows.items(), key=lambda kv: int(kv[0]))}}
            pieces.append({"piece_id": p.piece_id, "sizes": per_size})
        body = {"pattern_id": self.pattern_id, "pieces": pieces}
        raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()


class Modification(Strict):
    """사용자가 도안과 다르게 실제로 수행한 작업 (해당 단의 실제 증감)."""

    piece_id: str = Field(pattern=ID_LABEL)
    row: int = Field(ge=1, le=MAX_ROW)
    actual_delta: int = Field(ge=-MAX_STITCHES, le=MAX_STITCHES)
    note: str | None = Field(default=None, max_length=300)

    _clean = field_validator("note")(lambda cls, v: clean_text(v, 300))


class Measurement(Strict):
    piece_id: str = Field(pattern=ID_LABEL)
    row: int = Field(ge=0, le=MAX_ROW)
    stitches: int = Field(ge=0, le=MAX_STITCHES)


class Lifeline(Strict):
    piece_id: str = Field(pattern=ID_LABEL)
    row: int = Field(ge=0, le=MAX_ROW)


class Preferences(Strict):
    strategy: Literal["preserve", "fidelity"] = "preserve"
    tolerance_cm: float = Field(default=1.0, ge=0, le=20)
    stitches_per_minute: float = Field(default=25, gt=0, le=200)


class WorkLog(Strict):
    pattern_id: str = Field(pattern=ID_LABEL)
    based_on_version: str = Field(pattern=r"^[0-9A-Za-z._-]{1,20}$")
    size: str = Field(pattern=SIZE_LABEL)
    progress: dict[str, int] = Field(default_factory=dict)  # piece_id -> 완료한 마지막 단
    modifications: list[Modification] = Field(default_factory=list, max_length=500)
    measurements: list[Measurement] = Field(default_factory=list, max_length=500)
    lifelines: list[Lifeline] = Field(default_factory=list, max_length=100)
    preferences: Preferences = Field(default_factory=Preferences)
    processed_revisions: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("progress")
    @classmethod
    def _progress(cls, v: dict[str, int]) -> dict[str, int]:
        import re

        if len(v) > 12:
            raise ValueError("too many pieces")
        for k, row in v.items():
            if not re.match(ID_LABEL, k) or not 0 <= row <= MAX_ROW:
                raise ValueError("invalid progress")
        return v

    @field_validator("processed_revisions")
    @classmethod
    def _hashes(cls, v: list[str]) -> list[str]:
        import re

        for h in v:
            if not re.match(r"^[0-9a-f]{64}$", h):
                raise ValueError("invalid revision hash")
        return v

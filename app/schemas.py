"""API 요청 스키마 — pydantic 으로 형식·길이·범위를 검증하고 nh3 로 텍스트를 정제한다."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .engine.model import ID_LABEL, Pattern, WorkLog, clean_text

# 간단하고 보수적인 이메일 형식 검사 (RFC 전체를 받지 않음)
_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")


class In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Credentials(In):
    email: str = Field(min_length=6, max_length=254)
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if not _EMAIL.match(v):
            raise ValueError("invalid email")
        return v.lower()

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:  # bcrypt 는 72바이트 이후를 무시하므로 잘림 대신 거절
            raise ValueError("password too long")
        return v


class Register(Credentials):
    display_name: str = Field(min_length=1, max_length=40)

    @field_validator("display_name")
    @classmethod
    def _name(cls, v: str) -> str:
        cleaned = clean_text(v, 40) or ""
        if not cleaned:
            raise ValueError("invalid name")
        return cleaned


class Login(Credentials):
    password: str = Field(min_length=1, max_length=128)


class ProjectCreate(In):
    title: str = Field(min_length=1, max_length=80)
    pattern: Pattern
    worklog: WorkLog

    _t = field_validator("title")(lambda cls, v: clean_text(v, 80))


class AnalyzeIn(In):
    """수정 도안 파일(revision), 글 공지(notice_text), 읽어 둔 도안 문서(document_id) 중 하나."""
    revision: Pattern | None = None
    notice_text: str | None = Field(default=None, min_length=3, max_length=4000)
    document_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    source: str = Field(default="사용자가 직접 올림", max_length=60)

    _t = field_validator("notice_text")(lambda cls, v: clean_text(v, 4000))
    _s = field_validator("source")(lambda cls, v: clean_text(v, 60) or "사용자가 직접 올림")

    @model_validator(mode="after")
    def _one(self) -> "AnalyzeIn":
        if sum(x is not None for x in (self.revision, self.notice_text, self.document_id)) != 1:
            raise ValueError("revision, notice_text, document_id 중 하나만")
        return self


class RejectIn(In):
    message: str = Field(default="사용자가 거절했습니다.", max_length=200)

    _m = field_validator("message")(lambda cls, v: clean_text(v, 200) or "사용자가 거절했습니다.")


class ErrataIn(In):
    text: str = Field(min_length=3, max_length=4000)
    new_version: str = Field(default="errata", pattern=r"^[0-9A-Za-z._-]{1,20}$")

    _t = field_validator("text")(lambda cls, v: clean_text(v, 4000))


class AdoptIn(In):
    """조각별로 고른 복구안. 예: {"back": "compensate"}"""
    choices: dict[str, Literal["absorb", "compensate", "lifeline", "rip_exact"]] = Field(default_factory=dict)

    @field_validator("choices")
    @classmethod
    def _c(cls, v: dict) -> dict:
        if len(v) > 12 or any(not re.match(ID_LABEL, k) for k in v):
            raise ValueError("invalid choices")
        return v

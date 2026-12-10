"""Every error the contract allows. See Problem Statement 8.4 / ARCHITECTURE 13."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code
        self.body = {"error": code}


def malformed_json() -> ApiError:
    return ApiError(400, "MALFORMED_JSON")


def missing_field() -> ApiError:
    return ApiError(400, "MISSING_FIELD")


def invalid_field() -> ApiError:
    return ApiError(400, "INVALID_FIELD")


def unknown_type() -> ApiError:
    return ApiError(400, "UNKNOWN_TYPE")


def unknown_session() -> ApiError:
    return ApiError(400, "UNKNOWN_SESSION")


def unknown_account() -> ApiError:
    return ApiError(400, "UNKNOWN_ACCOUNT")


def payload_mismatch() -> ApiError:
    return ApiError(409, "PAYLOAD_MISMATCH")


def stale_seq() -> ApiError:
    return ApiError(409, "STALE_SEQ")


def compilation_failed() -> ApiError:
    return ApiError(422, "COMPILATION_FAILED")

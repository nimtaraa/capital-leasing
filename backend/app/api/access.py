from secrets import compare_digest

from fastapi import Header, HTTPException, Request


def check(key, value):
    if not key or not value or not compare_digest(key.encode(), value.encode()):
        raise HTTPException(403, 'Access denied')


def admin(request: Request, x_admin_key: str | None = Header(None)):
    check(request.app.state.settings.admin_api_key, x_admin_key)


def internal(request: Request, x_internal_key: str | None = Header(None)):
    s = request.app.state.settings
    if s.internal_api_key or s.human_transfer_enabled:
        check(s.internal_api_key, x_internal_key)


def callback(request: Request, x_internal_key: str | None = Header(None)):
    check(request.app.state.settings.internal_api_key, x_internal_key)

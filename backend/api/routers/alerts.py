"""Alerts router (Layer 8): notifications on the caller's own devices."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator, model_validator

from api.dependencies import CurrentUserDep, RedisDep, SettingsDep, demo_alerts_cap
from api.services import push

router = APIRouter()


class Device(BaseModel):
    endpoint: str = Field(..., max_length=1000)
    p256dh: str = Field(..., max_length=200)
    auth: str = Field(..., max_length=100)

    @field_validator("endpoint")
    @classmethod
    def _a_push_service(cls, value: str) -> str:
        if not push.allowed_address(value):
            raise ValueError("not the address of a known push service")
        return value

    @model_validator(mode="after")
    def _usable(self):
        if not push.valid_keys(self.p256dh, self.auth):
            raise ValueError("the browser's keys are not valid")
        return self


@router.get("/key", summary="Public key a browser subscribes with")
async def get_key(_: CurrentUserDep, settings: SettingsDep) -> dict[str, str]:
    """The key that ties a browser's subscription to this Kairos."""
    return {"key": push.public_key(settings)}


@router.post("/device", dependencies=[Depends(demo_alerts_cap)], summary="Send alerts to this browser")
async def add_device(payload: Device, current_user: CurrentUserDep, redis: RedisDep, settings: SettingsDep) -> dict[str, bool]:
    """Saves the browser for the signed-in person and, the first time, sends it a notification to show that
    it works; a browser its push service does not accept is not kept (502). The website calls this on every
    visit too, so a browser nobody opens for 30 days is dropped.
    Turning alerts off happens in the browser: its push service then refuses the next one, and we forget it.
    """
    try:
        new = await push.save_device(redis, current_user, payload.endpoint, payload.p256dh, payload.auth)
    except OverflowError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="No more devices can be added right now.")
    if new:
        taken = await push.send(redis, settings, [payload.model_dump()], {
            "title": "Alerts are on", "body": "New briefs will show here, even when Kairos is closed.",
            "url": "/briefs", "tag": "alerts-on",
        })
        if not taken:
            await push.forget_device(redis, payload.endpoint)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Your browser's alert service did not accept the test alert. Try again.")
    return {"new": new}

"""/users routes of Identity & Access: profile, two-step sign-in, passkeys, own data."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status
from fastapi.responses import JSONResponse

from app.api.dependencies import CurrentUser, SessionDep, SettingsDep
from app.api.routes.auth import clear_refresh_cookie
from app.schemas.auth import MfaEnableRequest, MfaRecoveryCodes, MfaSetup, MfaSetupRequest
from app.schemas.common import error_responses
from app.schemas.passkey import PasskeyOptions, PasskeyOptionsRequest, PasskeyRead, PasskeyRegister
from app.schemas.user import (
    DeleteAccountRequest,
    UserRead,
    UserUpdate,
)
from app.services import (
    account,
    mfa,
    passkeys,
)
from app.services import users as users_service

router = APIRouter(prefix="/users")


@router.get("/me", response_model=UserRead, responses=error_responses(401))
async def read_me(user: CurrentUser) -> UserRead:
    return UserRead.model_validate(user)


@router.patch("/me", response_model=UserRead, responses=error_responses(401, 409, 422))
async def update_me(body: UserUpdate, user: CurrentUser, session: SessionDep) -> UserRead:
    updated = await users_service.update_profile(session, user, body)
    return UserRead.model_validate(updated)


@router.post(
    "/me/mfa/setup",
    response_model=MfaSetup,
    responses=error_responses(400, 401, 409, 422),
    description="Start two-step sign-in: confirm the password, then scan the otpauth link (as a "
    "QR code) with an authenticator app and confirm with /me/mfa/enable.",
)
async def start_mfa_setup(
    body: MfaSetupRequest, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> MfaSetup:
    setup = await mfa.start_setup(session, settings, user, body.password)
    return MfaSetup(secret=setup.secret, otpauth_uri=setup.otpauth_uri)


@router.post(
    "/me/mfa/enable",
    response_model=MfaRecoveryCodes,
    responses=error_responses(400, 401, 409, 422),
)
async def enable_mfa(
    body: MfaEnableRequest, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> MfaRecoveryCodes:
    """Turn it on with a first code from the app; returns ten recovery codes, shown once."""
    return MfaRecoveryCodes(recovery_codes=await mfa.enable(session, settings, user, body.code))


@router.post(
    "/me/mfa/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(400, 401, 409, 422),
)
async def disable_mfa(body: MfaSetupRequest, user: CurrentUser, session: SessionDep) -> Response:
    """Turn it off (password needed; 409 MFA_REQUIRED_BY_LIBRARY for staff when required)."""
    await mfa.disable(session, user, body.password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/me/passkeys/options",
    response_model=PasskeyOptions,
    responses=error_responses(400, 401, 422),
    description="Start adding a passkey (password needed): options for "
    "navigator.credentials.create() and a state to send back.",
)
async def passkey_registration_options(
    body: PasskeyOptionsRequest, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> PasskeyOptions:
    options, state = await passkeys.registration_options(session, settings, user, body.password)
    return PasskeyOptions(options=options, state=state)


@router.post(
    "/me/passkeys",
    response_model=PasskeyRead,
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(400, 401, 409, 422),
)
async def add_passkey(
    body: PasskeyRegister, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> PasskeyRead:
    """Finish adding a passkey with the browser's answer."""
    made = await passkeys.register(
        session, settings, user, state=body.state, credential=body.credential, name=body.name
    )
    return PasskeyRead.model_validate(made)


@router.get("/me/passkeys", response_model=list[PasskeyRead], responses=error_responses(401))
async def list_passkeys(user: CurrentUser, session: SessionDep) -> list[PasskeyRead]:
    return [PasskeyRead.model_validate(p) for p in await passkeys.list_passkeys(session, user)]


@router.delete(
    "/me/passkeys/{passkey_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(401, 404),
)
async def remove_passkey(passkey_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> Response:
    await passkeys.remove(session, user, passkey_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me/export",
    responses=error_responses(401),
    description="Everything stored about the signed-in reader, as a JSON file.",
)
async def export_my_data(user: CurrentUser, session: SessionDep) -> JSONResponse:
    data = await account.export_data(session, user)
    return JSONResponse(
        data,
        headers={"Content-Disposition": 'attachment; filename="little-dragon-my-data.json"'},
    )


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=error_responses(400, 401, 409, 422),
    description="Deletes the account after checking the password: personal data is removed, "
    "orders stay for the library's records without the reader's name or contacts. 409 "
    "ACTIVE_ORDERS while books are requested or on loan; 409 ADMIN_ACCOUNT for administrators.",
)
async def delete_me(
    body: DeleteAccountRequest, user: CurrentUser, session: SessionDep, settings: SettingsDep
) -> Response:
    await account.delete_account(session, user, body.password)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response, settings)
    return response

"""Super Admin company routes. Port of src/app/api/admin/companies/{route,[uuid]/route}.ts.

Legacy-pinned order: 401 (Super Admin) -> for PATCH/DELETE the company lookup (404) BEFORE the body is read ->
body validation. Inputs legacy let crash with a 500 (non-string name, non-array emailDomains ...) answer 422 here.
"""

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.auth.dependencies import SessionDep, require_super_admin
from app.core.request import parse_json_body, parse_pagination
from app.core.response import errors, paginated, success, to_iso
from app.services import company_admin

router = APIRouter(prefix="/admin/companies", dependencies=[Depends(require_super_admin)])


def _bad_type(field: str, what: str) -> JSONResponse:
    return errors.validation_error({field: f"{field} must be {what}"})


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


@router.get("")
async def list_companies(request: Request, session: SessionDep) -> JSONResponse:
    page, page_size = parse_pagination(request)
    rows, total = await company_admin.list_companies(session, (page - 1) * page_size, page_size)
    data = [
        {
            "uuid": r.company.uuid,
            "name": r.company.name,
            "emailDomains": r.company.emailDomains,
            "oidcEnabled": r.company.oidcEnabled,
            "localAuthEnabled": r.company.localAuthEnabled,
            "userCount": r.user_count,
            "agentCount": r.agent_count,
            "createdAt": to_iso(r.company.createdAt),
        }
        for r in rows
    ]
    return paginated(data, page, page_size, total)


@router.post("")
async def create_company(request: Request, session: SessionDep) -> JSONResponse:
    body = await parse_json_body(request)
    body = body if isinstance(body, dict) else {}
    name = body.get("name")
    if not name or not isinstance(name, str) or name.strip() == "":
        return errors.validation_error({"name": "Name is required"})
    issuer, client_id = body.get("oidcIssuer"), body.get("oidcClientId")
    if issuer and not client_id:
        return errors.validation_error({"oidcClientId": "Client ID is required when OIDC Issuer is provided"})
    if client_id and not issuer:
        return errors.validation_error({"oidcIssuer": "OIDC Issuer is required when Client ID is provided"})
    domains = body.get("emailDomains", [])
    if domains is None:
        domains = []
    if not _is_str_list(domains):
        return _bad_type("emailDomains", "an array of strings")
    for key, value in (("oidcIssuer", issuer), ("oidcClientId", client_id)):
        if value is not None and not isinstance(value, str):
            return _bad_type(key, "a string")
    company = await company_admin.create_company(
        session,
        name.strip(),
        domains,
        issuer.strip() if isinstance(issuer, str) else None,
        client_id.strip() if isinstance(client_id, str) else None,
    )
    return success(
        {
            "uuid": company.uuid,
            "name": company.name,
            "emailDomains": company.emailDomains,
            "oidcIssuer": company.oidcIssuer,
            "oidcClientId": company.oidcClientId,
            "oidcEnabled": company.oidcEnabled,
            "userCount": 0,
            "agentCount": 0,
            "createdAt": to_iso(company.createdAt),
        }
    )


@router.get("/{uuid}")
async def get_company(uuid: str, session: SessionDep) -> JSONResponse:
    row = await company_admin.get_company(session, uuid)
    if row is None:
        return errors.not_found("Company")
    c = row.company
    return success(
        {
            "uuid": c.uuid,
            "name": c.name,
            "emailDomains": c.emailDomains,
            "oidcIssuer": c.oidcIssuer,
            "oidcClientId": c.oidcClientId,
            "oidcEnabled": c.oidcEnabled,
            "localAuthEnabled": c.localAuthEnabled,
            "userCount": row.user_count,
            "agentCount": row.agent_count,
            "projectCount": row.project_count,
            "createdAt": to_iso(c.createdAt),
            "updatedAt": to_iso(c.updatedAt),
        }
    )


@router.patch("/{uuid}")
async def update_company(uuid: str, request: Request, session: SessionDep) -> JSONResponse:
    if await company_admin.get_company(session, uuid) is None:
        return errors.not_found("Company")
    body = await parse_json_body(request)
    if not isinstance(body, dict) or "localAuthEnabled" in body:
        return errors.bad_request("Authentication mode cannot be changed through company editing")
    changes: dict[str, Any] = {}
    if "name" in body and body["name"] is not None:
        if not isinstance(body["name"], str):
            return _bad_type("name", "a string")
        if body["name"].strip() == "":
            return errors.validation_error({"name": "Name cannot be empty"})
        changes["name"] = body["name"].strip()
    if body.get("emailDomains") is not None:
        if not _is_str_list(body["emailDomains"]):
            return _bad_type("emailDomains", "an array of strings")
        changes["emailDomains"] = body["emailDomains"]
    for key in ("oidcIssuer", "oidcClientId"):
        if key in body:
            if body[key] is not None and not isinstance(body[key], str):
                return _bad_type(key, "a string")
            changes[key] = body[key]
    if body.get("oidcEnabled") is not None:
        if not isinstance(body["oidcEnabled"], bool):
            return _bad_type("oidcEnabled", "a boolean")
        changes["oidcEnabled"] = body["oidcEnabled"]
    updated = await company_admin.update_company(session, uuid, changes)
    return success(
        {
            "uuid": updated.uuid,
            "name": updated.name,
            "emailDomains": updated.emailDomains,
            "oidcIssuer": updated.oidcIssuer,
            "oidcClientId": updated.oidcClientId,
            "oidcEnabled": updated.oidcEnabled,
            "createdAt": to_iso(updated.createdAt),
            "updatedAt": to_iso(updated.updatedAt),
        }
    )


@router.delete("/{uuid}")
async def delete_company(uuid: str, session: SessionDep) -> JSONResponse:
    if await company_admin.get_company(session, uuid) is None:
        return errors.not_found("Company")
    await company_admin.delete_company(session, uuid)
    return success({"deleted": True})

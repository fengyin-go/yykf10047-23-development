"""观测附件单 / 上传回执 / 更正提交 / 证据台账接口。

路径统一挂在 ``/api/observation-attachments`` 下，同时在结论路由下提供
``/api/conclusion/{id}/evidence`` 等嵌套入口。收件接口同时接受 JSON
（content_base64/content）与 multipart 表单上传，方便前端与验收脚本使用。
"""
from __future__ import annotations

from urllib.parse import quote
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from app.attachments import AttachmentError, attachment_service

router = APIRouter(prefix="/api", tags=["观测附件"])


# --------------------------------------------------------------------------- 请求模型
class SlipCreateBody(BaseModel):
    observation_id: int | str
    items: list[Any] = Field(default_factory=list)
    conclusion_id: int | str | None = None
    conclusion_no: str | None = None
    title: str | None = None
    registered_by: str | None = None
    remark: str | None = None


class LinkBody(BaseModel):
    conclusion_id: int | str | None = None
    conclusion_no: str | None = None


class ActorBody(BaseModel):
    actor: str | None = None


class ReviseBody(BaseModel):
    correction_id: int | None = None
    files: list[dict[str, Any]] | None = None
    actor: str | None = None
    note: str | None = None


def biz_error(exc: AttachmentError) -> JSONResponse:
    # 与全站动作接口约定一致：业务校验失败也返回 200 + ok=false，便于脚本按回执判定。
    return JSONResponse(status_code=200, content={"ok": False, "message": exc.message})


def content_disposition(filename: str) -> dict[str, str]:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii").strip() or "attachment"
    return {
        "Content-Disposition": (
            f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
        )
    }


async def parse_upload_payload(request: Request, *, multi_files: bool = False) -> dict[str, Any]:
    """把 JSON 或 multipart 请求统一成领域服务需要的 dict。"""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        payload: dict[str, Any] = {
            key: value for key, value in form.items() if not hasattr(value, "read")
        }
        uploads = [
            value for key, value in form.multi_items()
            if hasattr(value, "read") and key in ("file", "attachment", "files", "attachments")
        ]
        if not uploads:  # 兼容任意文件字段名
            uploads = [value for _, value in form.multi_items() if hasattr(value, "read")]
        file_items: list[dict[str, Any]] = []
        for upload in uploads:
            data = await upload.read()
            file_items.append({
                "filename": upload.filename or "附件",
                "content_base64": __import__("base64").b64encode(data).decode("ascii"),
                "content_type": upload.content_type or "",
            })
        if multi_files:
            payload["files"] = file_items
        elif file_items:
            payload.update(file_items[0])
        return payload
    return await request.json()


# --------------------------------------------------------------------------- 附件单
@router.get("/observation-attachments/slips")
def list_slips(
    observation_id: int | str | None = None,
    conclusion_id: int | str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    items = attachment_service.list_slips(
        observation_id=observation_id, conclusion_id=conclusion_id, status=status
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/observation-attachments/slips")
def create_slip(body: SlipCreateBody) -> dict[str, Any]:
    try:
        slip = attachment_service.create_slip(
            observation_id=body.observation_id,
            items=body.items,
            conclusion_id=body.conclusion_id,
            conclusion_no=body.conclusion_no,
            title=body.title,
            registered_by=body.registered_by,
            remark=body.remark,
        )
    except AttachmentError as exc:
        return biz_error(exc)
    return {"ok": True, "message": f"观测附件单 {slip['slip_no']} 已登记，可按上传回执续收", "slip": slip}


@router.get("/observation-attachments/slips/{slip_id}")
def get_slip(slip_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "slip": attachment_service.get_slip(slip_id)}
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/observation-attachments/observations/{observation_id}/slip")
def get_observation_slip(observation_id: int) -> dict[str, Any]:
    slip = attachment_service.get_latest_slip_by_observation(observation_id)
    return {"ok": True, "slip": slip}


@router.post("/observation-attachments/slips/{slip_id}/link")
def link_slip(slip_id: int, body: LinkBody) -> dict[str, Any]:
    try:
        slip = attachment_service.link_conclusion(
            slip_id, conclusion_id=body.conclusion_id, conclusion_no=body.conclusion_no
        )
    except AttachmentError as exc:
        return biz_error(exc)
    return {"ok": True, "message": f"附件单 {slip['slip_no']} 已关联结论 {slip['conclusion_no']}", "slip": slip}


@router.post("/observation-attachments/slips/{slip_id}/resume")
def resume_slip(slip_id: int, body: ActorBody | None = None) -> dict[str, Any]:
    """刷新/断线后按原单恢复：返回原单全部槽位与已存回执，不新建单据。"""
    try:
        slip = attachment_service.get_slip(slip_id)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    pending = [item for item in slip["items"] if item["status"] != "已收件"]
    return {
        "ok": True,
        "message": f"已从原单 {slip['slip_no']} 恢复：已收 {slip['received_count']}/{slip['item_count']} 件",
        "slip": slip,
        "next_pending": pending,
        "resume_hint": "请对未收件槽位逐件上传；已有回执的槽位重复提交只会沿用原回执",
    }


@router.post("/observation-attachments/slips/{slip_id}/receive")
async def receive_part(slip_id: int, request: Request) -> dict[str, Any]:
    payload = await parse_upload_payload(request)
    try:
        return attachment_service.receive_part(slip_id, payload)
    except AttachmentError as exc:
        return biz_error(exc)


# 语义别名：/receipts 与 /receive 等价（按槽位收件并产出回执）。
router.add_api_route(
    "/observation-attachments/slips/{slip_id}/receipts",
    receive_part,
    methods=["POST"],
    tags=["观测附件"],
)


@router.post("/observation-attachments/slips/{slip_id}/complete")
def complete_slip(slip_id: int, body: ActorBody | None = None) -> dict[str, Any]:
    try:
        return attachment_service.complete_slip(slip_id, actor=(body.actor if body else None))
    except AttachmentError as exc:
        return biz_error(exc)


# --------------------------------------------------------------------------- 回执内容
@router.get("/observation-attachments/receipts/{receipt_id}")
def get_receipt(receipt_id: int) -> dict[str, Any]:
    doc = attachment_service._load_doc()  # noqa: SLF001
    receipt = next((r for r in doc["receipts"] if r["id"] == receipt_id), None)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"上传回执 {receipt_id} 不存在")
    return {"ok": True, "receipt": attachment_service.receipt_view(receipt, with_content=False)}


@router.get("/observation-attachments/receipts/{receipt_id}/slip")
def get_receipt_slip(receipt_id: int) -> dict[str, Any]:
    """按上传回执恢复其所属原单：回执持有 slip_id，刷新后可直接回到原单接续。"""
    doc = attachment_service._load_doc()  # noqa: SLF001
    receipt = next((r for r in doc["receipts"] if r["id"] == receipt_id), None)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"上传回执 {receipt_id} 不存在")
    slip = attachment_service.get_slip(receipt["slip_id"])
    return {"ok": True, "receipt": attachment_service.receipt_view(receipt), "slip": slip}


@router.get("/observation-attachments/receipts/{receipt_id}/content")
def receipt_content(receipt_id: int) -> Response:
    try:
        data, filename, content_type = attachment_service.receipt_content(receipt_id)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return Response(content=data, media_type=content_type, headers=content_disposition(filename))


# --------------------------------------------------------------------------- 更正提交
@router.post("/observation-attachments/corrections")
async def submit_correction(request: Request) -> dict[str, Any]:
    payload = await parse_upload_payload(request, multi_files=True)
    try:
        return attachment_service.submit_correction(payload)
    except AttachmentError as exc:
        return biz_error(exc)


@router.get("/observation-attachments/corrections")
def list_corrections(observation_id: int | str | None = None) -> dict[str, Any]:
    items = attachment_service.list_corrections(observation_id=observation_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/observation-attachments/corrections/{correction_id}")
def get_correction(correction_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "correction": attachment_service.get_correction(correction_id)}
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/observation-attachments/corrections/{correction_id}/files/{file_ref}/content")
def correction_file_content(correction_id: int, file_ref: str) -> Response:
    try:
        data, filename, content_type = attachment_service.correction_file_content(correction_id, file_ref)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return Response(content=data, media_type=content_type, headers=content_disposition(filename))


# --------------------------------------------------------------------------- 证据包
@router.get("/observation-attachments/packages")
def list_packages(
    conclusion_id: int | str | None = None,
    observation_id: int | str | None = None,
    slip_id: int | str | None = None,
) -> dict[str, Any]:
    items = attachment_service.list_packages(
        conclusion_id=conclusion_id, observation_id=observation_id, slip_id=slip_id
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/observation-attachments/packages/{package_id}")
def get_package(package_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "package": attachment_service.get_package(package_id)}
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/observation-attachments/packages/{package_id}/files/{file_ref}/content")
def package_file_content(package_id: int, file_ref: str) -> Response:
    try:
        data, filename, content_type = attachment_service.package_file_content(package_id, file_ref)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return Response(content=data, media_type=content_type, headers=content_disposition(filename))


@router.post("/observation-attachments/packages/{package_id}/revise")
def revise_package(package_id: int, body: ReviseBody) -> dict[str, Any]:
    try:
        return attachment_service.revise_package(
            package_id,
            correction_id=body.correction_id,
            files=body.files,
            actor=body.actor,
            note=body.note,
        )
    except AttachmentError as exc:
        return biz_error(exc)


# --------------------------------------------------------------------------- 台账与采用快照
@router.get("/observation-attachments/ledger")
def list_ledger(
    conclusion_id: int | str | None = None,
    observation_id: int | str | None = None,
) -> dict[str, Any]:
    items = attachment_service.list_ledger(conclusion_id=conclusion_id, observation_id=observation_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/observation-attachments/adoptions")
def list_adoptions(conclusion_id: int | str | None = None) -> dict[str, Any]:
    items = attachment_service.list_adoptions(conclusion_id=conclusion_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/observation-attachments/adoptions/{adoption_id}")
def get_adoption(adoption_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "adoption": attachment_service.get_adoption(adoption_id)}
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/observation-attachments/adoptions/{adoption_id}/files/{file_ref}/content")
def adoption_file_content(adoption_id: int, file_ref: str) -> Response:
    try:
        data, filename, content_type = attachment_service.adoption_file_content(adoption_id, file_ref)
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return Response(content=data, media_type=content_type, headers=content_disposition(filename))


# --------------------------------------------------------------------------- 结论页聚合入口
@router.get("/conclusion/{conclusion_id}/evidence")
def conclusion_evidence(conclusion_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, **attachment_service.conclusion_evidence(conclusion_id)}
    except AttachmentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/conclusion/{conclusion_id}/attachment-slips")
def conclusion_attachment_slips(conclusion_id: int) -> dict[str, Any]:
    items = attachment_service.list_slips(conclusion_id=conclusion_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/conclusion/{conclusion_id}/attachment-slips")
def create_conclusion_slip(conclusion_id: int, body: SlipCreateBody) -> dict[str, Any]:
    try:
        slip = attachment_service.create_slip(
            observation_id=body.observation_id,
            items=body.items,
            conclusion_id=conclusion_id,
            title=body.title,
            registered_by=body.registered_by,
            remark=body.remark,
        )
    except AttachmentError as exc:
        return biz_error(exc)
    return {"ok": True, "message": f"已为结论 {conclusion_id} 登记观测附件单 {slip['slip_no']}", "slip": slip}

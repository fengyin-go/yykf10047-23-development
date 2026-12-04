"""观测附件单领域：可按回执恢复的附件单、逐件收件核对、更正提交隔离、
完整证据包、结论证据台账与审核采用快照。

持久化：全部领域对象保存在 sqlite 的 ``att_doc`` 单行 JSON 文档中，
每次收件 / 收齐 / 采用都在一个 ``BEGIN IMMEDIATE`` 事务内完成，因此：

* 原单清单位（slot）只接受本单登记的续收，回执与槽位一一对应；
* 同名更正附件是独立的更正提交，按观测留痕但永远不顶替原单余件；
* 同一提交（幂等键 / 同槽同内容重放 / 重复收齐）只产生一份可用完整证据；
* 结论审核只能采用已收齐证据，采用时固化文件内容快照，更正版不影响旧证据回查。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from app.store import store

DOMAIN_KEY = "attachment_domain"
DOC_ROW_ID = 1

SLIP_RECEIVING = "收件中"
SLIP_COMPLETE = "已收齐"
SLOT_PENDING = "待收件"
SLOT_RECEIVED = "已收件"
PACKAGE_ORIGINAL = "原始收齐"
PACKAGE_CORRECTION = "更正版"
LEDGER_READY = "完整证据已同步"


class AttachmentError(Exception):
    """业务校验失败；router 层统一转成 ``{ok: false, message}``。"""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_content(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_content(payload: dict[str, Any]) -> bytes:
    """从 JSON 提交里取出附件字节：支持 content_base64 或纯文本 content。"""
    if payload.get("content_base64"):
        try:
            return base64.b64decode(str(payload["content_base64"]), validate=True)
        except Exception as exc:  # binascii.Error
            raise AttachmentError("附件内容不是合法的 base64 编码") from exc
    if payload.get("content") is not None:
        value = payload["content"]
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False).encode("utf-8")
        return str(value).encode("utf-8")
    raise AttachmentError("缺少附件内容（content 或 content_base64）")


def normalize_files(raw: Any) -> list[dict[str, Any]]:
    """把单次提交的 files 数组规范成 ``[{filename, data, sha256, content_type}]``。"""
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise AttachmentError("附件列表格式不正确")
    files: list[dict[str, Any]] = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise AttachmentError(f"第 {index} 件附件格式不正确")
        filename = str(item.get("filename") or item.get("name") or f"附件{index}").strip()
        data = decode_content(item)
        if not data:
            raise AttachmentError(f"附件「{filename}」内容为空")
        digest = sha256_bytes(data)
        claimed = item.get("sha256") or item.get("content_sha256")
        if claimed and str(claimed).strip().lower() != digest:
            raise AttachmentError(f"附件「{filename}」内容核对失败：哈希与提交回执不一致")
        files.append(
            {
                "filename": filename,
                "data": data,
                "sha256": digest,
                "size": len(data),
                "content_type": str(item.get("content_type") or item.get("media_type") or ""),
            }
        )
    return files


def default_doc() -> dict[str, Any]:
    return {
        "seq": {"slip": 0, "receipt": 0, "correction": 0, "package": 0, "ledger": 0, "adoption": 0},
        "slips": [],
        "receipts": [],
        "corrections": [],
        "packages": [],
        "ledger": [],
        "adoptions": [],
    }


class AttachmentService:
    """附件领域服务；所有公开方法只操作 att_doc 文档与只读业务模块。"""

    # ------------------------------------------------------------------ 持久化
    @contextmanager
    def _doc_tx(self, external_db: Any | None = None) -> Iterator[tuple[dict[str, Any], Any]]:
        """打开领域文档事务。

        传入 ``external_db`` 时复用调用方事务连接（结论审核与结论状态同事务提交），
        否则自开一个 ``BEGIN IMMEDIATE`` 连接。yield ``(doc, db)``，退出时落盘。
        """
        if external_db is not None:
            db = external_db
            row = db.execute("SELECT doc FROM att_doc WHERE id=?", (DOC_ROW_ID,)).fetchone()
            doc = json.loads(row[0]) if row and row[0] != "{}" else default_doc()
            yield doc, db
            db.execute(
                "INSERT INTO att_doc (id, doc) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET doc=excluded.doc",
                (DOC_ROW_ID, json.dumps(doc, ensure_ascii=False)),
            )
            return

        from contextlib import closing

        with closing(store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT doc FROM att_doc WHERE id=?", (DOC_ROW_ID,)).fetchone()
            doc = json.loads(row[0]) if row and row[0] != "{}" else default_doc()
            try:
                yield doc, db
            except Exception:
                db.rollback()
                raise
            db.execute(
                "INSERT INTO att_doc (id, doc) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET doc=excluded.doc",
                (DOC_ROW_ID, json.dumps(doc, ensure_ascii=False)),
            )

    def _load_doc(self) -> dict[str, Any]:
        with store.connect() as db:
            row = db.execute("SELECT doc FROM att_doc WHERE id=?", (DOC_ROW_ID,)).fetchone()
        if not row or row[0] == "{}":
            return default_doc()
        return json.loads(row[0])

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _observation(observation_id: Any) -> dict[str, Any] | None:
        try:
            oid = int(observation_id)
        except (TypeError, ValueError):
            return None
        return store.find("observation", oid)

    @staticmethod
    def _conclusion(conclusion_id: Any) -> dict[str, Any] | None:
        try:
            cid = int(conclusion_id)
        except (TypeError, ValueError):
            return None
        return store.find("conclusion", cid)

    @staticmethod
    def _conclusion_by_no(conclusion_no: str) -> dict[str, Any] | None:
        if not conclusion_no:
            return None
        return next(
            (row for row in store.rows("conclusion") if str(row.get("结论编号", "")) == str(conclusion_no)),
            None,
        )

    @staticmethod
    def _obs_snapshot(obs: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": obs.get("id"),
            "观测时间": obs.get("观测时间", ""),
            "观测指标": obs.get("观测指标", ""),
            "测量数值": obs.get("测量数值", ""),
            "仪器编号": obs.get("仪器编号", ""),
            "负责人": obs.get("负责人", ""),
        }

    @staticmethod
    def _next_id(doc: dict[str, Any], kind: str) -> int:
        doc["seq"][kind] = int(doc["seq"].get(kind, 0)) + 1
        return doc["seq"][kind]

    @staticmethod
    def _public_file(file: dict[str, Any], *, with_content: bool = False) -> dict[str, Any]:
        item = {
            "file_id": file.get("file_id"),
            "slot_id": file.get("slot_id"),
            "receipt_id": file.get("receipt_id"),
            "correction_id": file.get("correction_id"),
            "name": file.get("name", ""),
            "filename": file.get("filename", ""),
            "sha256": file.get("sha256", ""),
            "size": file.get("size", 0),
            "content_type": file.get("content_type", ""),
        }
        if file.get("revision_of"):
            item["revision_of"] = file["revision_of"]
        if with_content:
            item["content_base64"] = file.get("content_base64", "")
        return item

    def receipt_view(self, receipt: dict[str, Any], *, with_content: bool = False) -> dict[str, Any]:
        view = {
            key: value
            for key, value in receipt.items()
            if key not in ("content_base64",) or with_content
        }
        return view

    def slip_view(
        self, slip: dict[str, Any], *, with_content: bool = False, doc: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if doc is None:
            doc = self._load_doc()
        receipts_by_id = {r["id"]: r for r in doc.get("receipts", [])}
        packages_by_id = {p["id"]: p for p in doc.get("packages", [])}
        items: list[dict[str, Any]] = []
        for slot in slip["items"]:
            item = dict(slot)
            receipt = receipts_by_id.get(slot.get("receipt_id")) if slot.get("receipt_id") else None
            if receipt is not None:
                item["receipt"] = self.receipt_view(receipt, with_content=with_content)
            items.append(item)
        package = packages_by_id.get(slip["latest_package_id"]) if slip.get("latest_package_id") else None
        view = {k: v for k, v in slip.items() if k != "items"}
        view["items"] = items
        view["received_count"] = sum(1 for slot in slip["items"] if slot["status"] == SLOT_RECEIVED)
        view["item_count"] = len(slip["items"])
        view["package"] = self.package_view(package, with_content=with_content)
        return view

    # ------------------------------------------------------------------ 登记附件单
    def create_slip(
        self,
        *,
        observation_id: Any,
        items: list[Any],
        conclusion_id: Any = None,
        conclusion_no: str | None = None,
        title: str | None = None,
        registered_by: str | None = None,
        remark: str | None = None,
    ) -> dict[str, Any]:
        obs = self._observation(observation_id)
        if obs is None:
            raise AttachmentError(f"原观测 {observation_id} 不存在，无法登记观测附件单", status_code=404)

        conclusion = None
        if conclusion_id is not None and str(conclusion_id).strip():
            conclusion = self._conclusion(conclusion_id)
            if conclusion is None:
                raise AttachmentError(f"关联实验结论 {conclusion_id} 不存在", status_code=404)
        elif conclusion_no:
            conclusion = self._conclusion_by_no(str(conclusion_no).strip())
            if conclusion is None:
                raise AttachmentError(f"关联实验结论编号 {conclusion_no} 不存在", status_code=404)

        manifest: list[dict[str, Any]] = []
        for index, raw_item in enumerate(items, start=1):
            if isinstance(raw_item, str):
                name, note = raw_item.strip(), ""
            elif isinstance(raw_item, dict):
                name = str(raw_item.get("name") or raw_item.get("filename") or "").strip()
                note = str(raw_item.get("note") or raw_item.get("remark") or "")
            else:
                name, note = "", ""
            if not name:
                raise AttachmentError(f"第 {index} 件附件缺少登记名称")
            manifest.append(
                {
                    "slot_id": f"slot-{index}",
                    "seq": index,
                    "name": name,
                    "note": note,
                    "status": SLOT_PENDING,
                    "receipt_id": None,
                    "received_at": None,
                    "sha256": None,
                    "filename": None,
                }
            )
        if not manifest:
            raise AttachmentError("附件清单至少登记一件附件")

        with self._doc_tx() as (doc, _db):
            slip_id = self._next_id(doc, "slip")
            slip_no = f"OBS-ATT-{slip_id:04d}"
            slip = {
                "id": slip_id,
                "slip_no": slip_no,
                "observation_id": obs["id"],
                "observation_snapshot": self._obs_snapshot(obs),
                "conclusion_id": conclusion["id"] if conclusion else None,
                "conclusion_no": conclusion.get("结论编号", "") if conclusion else "",
                "title": title or f"观测{obs['id']}附件清单（{obs.get('观测指标', '')}）",
                "registered_by": registered_by or "结论经办人",
                "remark": remark or "",
                "status": SLIP_RECEIVING,
                "items": manifest,
                "receipt_ids": [],
                "package_id": None,
                "latest_package_id": None,
                "ledger_id": None,
                "created_at": now_text(),
                "updated_at": now_text(),
                "events": [
                    {
                        "at": now_text(),
                        "type": "登记附件清单",
                        "actor": registered_by or "结论经办人",
                        "detail": f"登记 {len(manifest)} 件附件：{'、'.join(slot['name'] for slot in manifest)}",
                    }
                ],
            }
            doc["slips"].append(slip)
            return self.slip_view(slip, doc=doc)

    def list_slips(
        self,
        *,
        observation_id: Any = None,
        conclusion_id: Any = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        doc = self._load_doc()
        slips = doc["slips"]
        if observation_id not in (None, ""):
            try:
                oid = int(observation_id)
            except (TypeError, ValueError):
                oid = observation_id
            slips = [s for s in slips if s["observation_id"] == oid]
        if conclusion_id not in (None, ""):
            try:
                cid = int(conclusion_id)
            except (TypeError, ValueError):
                cid = conclusion_id
            slips = [s for s in slips if s.get("conclusion_id") == cid]
        if status:
            slips = [s for s in slips if s["status"] == status]
        return [self.slip_view(s, doc=doc) for s in reversed(slips)]

    def get_slip(self, slip_id: int) -> dict[str, Any]:
        doc = self._load_doc()
        slip = next((s for s in doc["slips"] if s["id"] == int(slip_id)), None)
        if slip is None:
            raise AttachmentError(f"观测附件单 {slip_id} 不存在", status_code=404)
        return self.slip_view(slip, doc=doc)

    def get_latest_slip_by_observation(self, observation_id: Any) -> dict[str, Any] | None:
        doc = self._load_doc()
        try:
            oid = int(observation_id)
        except (TypeError, ValueError):
            oid = observation_id
        slips = [s for s in doc["slips"] if s["observation_id"] == oid]
        if not slips:
            return None
        return self.slip_view(slips[-1], doc=doc)

    def link_conclusion(self, slip_id: int, *, conclusion_id: Any = None, conclusion_no: str | None = None) -> dict[str, Any]:
        conclusion = None
        if conclusion_id is not None and str(conclusion_id).strip():
            conclusion = self._conclusion(conclusion_id)
        elif conclusion_no:
            conclusion = self._conclusion_by_no(str(conclusion_no).strip())
        if conclusion is None:
            raise AttachmentError("关联实验结论不存在", status_code=404)
        with self._doc_tx() as (doc, _db):
            slip = self._find_slip(doc, slip_id)
            slip["conclusion_id"] = conclusion["id"]
            slip["conclusion_no"] = conclusion.get("结论编号", "")
            slip["updated_at"] = now_text()
            slip["events"].append(
                {"at": now_text(), "type": "关联结论", "actor": "结论经办人",
                 "detail": f"附件单关联实验结论 {slip['conclusion_no']}"}
            )
            if slip["status"] == SLIP_COMPLETE:
                self._sync_ledger_locked(doc, slip)
            return self.slip_view(slip, doc=doc)

    @staticmethod
    def _find_slip(doc: dict[str, Any], slip_id: int) -> dict[str, Any]:
        slip = next((s for s in doc["slips"] if s["id"] == int(slip_id)), None)
        if slip is None:
            raise AttachmentError(f"观测附件单 {slip_id} 不存在", status_code=404)
        return slip

    # ------------------------------------------------------------------ 逐件收件
    def receive_part(
        self,
        slip_id: int,
        payload: dict[str, Any],
        *,
        external_db: Any | None = None,
    ) -> dict[str, Any]:
        """向原单的一个登记槽位收件；重复提交幂等，绝不替换已收件槽位。"""
        files = normalize_files(payload.get("files") if payload.get("files") is not None
                                else [payload] if payload.get("content") is not None or payload.get("content_base64") else [])
        if not files:
            raise AttachmentError("缺少上传附件")
        # 一次收件请求只允许一件（一个槽位一件）；多件请逐件续收。
        if len(files) != 1:
            raise AttachmentError("每次收件只能提交一件附件，请按清单逐件上传")
        uploaded = files[0]

        with self._doc_tx(external_db) as (doc, _db):
            slip = self._find_slip(doc, slip_id)
            obs = self._observation(slip["observation_id"])
            if obs is None:
                raise AttachmentError(f"原观测 {slip['observation_id']} 已不存在，停止收件核对")
            claimed_obs = payload.get("observation_id")
            if claimed_obs not in (None, ""):
                try:
                    if int(claimed_obs) != int(slip["observation_id"]):
                        raise AttachmentError(
                            f"收件核对失败：提交指向观测 {claimed_obs}，与原单观测 {slip['observation_id']} 不一致"
                        )
                except (TypeError, ValueError) as exc:
                    raise AttachmentError("收件核对失败：观测标识不正确") from exc

            slot = self._resolve_slot(slip, payload, uploaded["filename"])

            # 幂等：同一幂等键 / 同一槽位相同内容重放 → 回原回执，不新增附件。
            idem_key = str(payload.get("idempotency_key") or "").strip() or None
            existing_by_key = None
            if idem_key:
                existing_by_key = next(
                    (r for r in doc["receipts"] if r.get("idempotency_key") == idem_key
                     and r["slip_id"] == slip["id"]),
                    None,
                )
            if existing_by_key is not None:
                return self._receive_result(doc, slip, existing_by_key, duplicate=True)

            if slot["status"] == SLOT_RECEIVED and slot.get("receipt_id"):
                old = next(r for r in doc["receipts"] if r["id"] == slot["receipt_id"])
                if old["sha256"] == uploaded["sha256"] and old.get("filename") == uploaded["filename"]:
                    return self._receive_result(doc, slip, old, duplicate=True)
                raise AttachmentError(
                    f"清单位「{slot['name']}」已由回执 {old['receipt_no']} 收件，原单余件/已收件不能被替换；"
                    "同名更正请通过「更正附件提交」独立收件"
                )

            receipt_id = self._next_id(doc, "receipt")
            receipt_no = f"RCP-{receipt_id:06d}"
            actor = str(payload.get("actor") or payload.get("operator") or "结论经办人").strip()
            receipt = {
                "id": receipt_id,
                "receipt_no": receipt_no,
                "kind": "原单收件",
                "slip_id": slip["id"],
                "slip_no": slip["slip_no"],
                "slot_id": slot["slot_id"],
                "seq": slot["seq"],
                "registered_name": slot["name"],
                "filename": uploaded["filename"],
                "content_base64": encode_content(uploaded["data"]),
                "sha256": uploaded["sha256"],
                "size": uploaded["size"],
                "content_type": uploaded["content_type"],
                "actor": actor,
                "submission_id": str(payload.get("submission_id") or f"SUB-{receipt_id:06d}"),
                "idempotency_key": idem_key,
                "observation_id": slip["observation_id"],
                "observation_verified": {
                    "at": now_text(),
                    "ok": True,
                    "observation_id": obs["id"],
                    "snapshot": self._obs_snapshot(obs),
                },
                "verified": True,
                "verify_message": "已核对原观测存在且归属一致，附件内容哈希校验通过",
                "created_at": now_text(),
            }
            doc["receipts"].append(receipt)
            slot["status"] = SLOT_RECEIVED
            slot["receipt_id"] = receipt_id
            slot["received_at"] = receipt["created_at"]
            slot["sha256"] = receipt["sha256"]
            slot["filename"] = receipt["filename"]
            slip["receipt_ids"].append(receipt_id)
            slip["updated_at"] = receipt["created_at"]
            slip["events"].append({
                "at": receipt["created_at"],
                "type": "收到附件",
                "actor": actor,
                "detail": f"第 {slot['seq']} 件「{slot['name']}」收件，回执 {receipt_no}，"
                          f"sha256={receipt['sha256'][:12]}…",
                "receipt_no": receipt_no,
            })

            package = None
            ledger = None
            if all(s["status"] == SLOT_RECEIVED for s in slip["items"]):
                package, ledger = self._complete_slip_locked(doc, slip, actor=actor)
            return self._receive_result(doc, slip, receipt, duplicate=False, package=package, ledger=ledger)

    def _resolve_slot(self, slip: dict[str, Any], payload: dict[str, Any], filename: str) -> dict[str, Any]:
        slot_id = payload.get("slot_id")
        if slot_id:
            slot = next((s for s in slip["items"] if s["slot_id"] == str(slot_id)), None)
            if slot is None:
                raise AttachmentError(f"附件单 {slip['slip_no']} 没有登记槽位 {slot_id}", status_code=404)
            return slot
        seq = payload.get("seq")
        if seq not in (None, ""):
            try:
                seq_int = int(seq)
            except (TypeError, ValueError) as exc:
                raise AttachmentError("槽位序号不正确") from exc
            slot = next((s for s in slip["items"] if s["seq"] == seq_int), None)
            if slot is None:
                raise AttachmentError(f"附件单 {slip['slip_no']} 没有第 {seq_int} 件登记项", status_code=404)
            return slot
        # 未显式给槽位时，只允许按登记名称唯一匹配待收件槽位；同名多槽位必须显式指定。
        pending = [s for s in slip["items"] if s["status"] == SLOT_PENDING]
        matches = [s for s in pending if s["name"] == filename]
        if len(matches) == 1:
            return matches[0]
        if not pending:
            raise AttachmentError("该附件单清单已全部收件，重复提交不会生成新附件")
        raise AttachmentError("请指定要续收的登记槽位 slot_id（存在同名登记项时不能仅按文件名投递）")

    def _receive_result(
        self,
        doc: dict[str, Any],
        slip: dict[str, Any],
        receipt: dict[str, Any],
        *,
        duplicate: bool,
        package: dict[str, Any] | None = None,
        ledger: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if package is None and slip.get("package_id"):
            package = self._package_by_id(doc, slip["package_id"])
        if ledger is None and slip.get("ledger_id"):
            ledger = next((l for l in doc["ledger"] if l["id"] == slip["ledger_id"]), None)
        return {
            "ok": True,
            "duplicate": duplicate,
            "message": (
                f"收到附件并生成回执 {receipt['receipt_no']}（重复提交，沿用原回执，未生成新附件）"
                if duplicate else f"附件收件成功，上传回执 {receipt['receipt_no']}"
            ),
            "receipt": self.receipt_view(receipt),
            "slip": self.slip_view(slip, doc=doc),
            "package": self.package_view(package, with_content=False) if package else None,
            "ledger": ledger,
        }

    # ------------------------------------------------------------------ 收齐 / 同步
    def complete_slip(self, slip_id: int, *, actor: str | None = None) -> dict[str, Any]:
        """显式收齐并同步台账；重复调用幂等，只返回同一份完整证据包。"""
        with self._doc_tx() as (doc, _db):
            slip = self._find_slip(doc, slip_id)
            pending = [s for s in slip["items"] if s["status"] != SLOT_RECEIVED]
            if pending and not slip.get("package_id"):
                names = "、".join(f"第{s['seq']}件「{s['name']}」" for s in pending)
                raise AttachmentError(f"附件清单尚未收齐，待收件：{names}")
            was_complete = bool(slip.get("package_id"))
            package, ledger = self._complete_slip_locked(doc, slip, actor=actor or "结论经办人")
            return {
                "ok": True,
                "already_complete": was_complete,
                "message": f"附件单 {slip['slip_no']} 已收齐，完整证据 {package['package_no']} 已同步证据台账"
                          + ("（重复收齐，沿用同一份完整证据）" if was_complete else ""),
                "slip": self.slip_view(slip, doc=doc),
                "package": self.package_view(package),
                "ledger": ledger,
            }

    def _complete_slip_locked(
        self, doc: dict[str, Any], slip: dict[str, Any], *, actor: str
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """收齐建包 + 台账同步；调用方持有文档事务。幂等。"""
        existing = self._package_by_id(doc, slip["package_id"]) if slip.get("package_id") else None
        if existing is not None:
            ledger = next((l for l in doc["ledger"] if l["id"] == slip.get("ledger_id")), None)
            return existing, ledger

        receipts = {r["id"]: r for r in doc["receipts"]}
        files: list[dict[str, Any]] = []
        for slot in sorted(slip["items"], key=lambda s: s["seq"]):
            receipt = receipts.get(slot.get("receipt_id")) if slot.get("receipt_id") else None
            if receipt is None:
                raise AttachmentError(f"清单位「{slot['name']}」缺少收件回执，无法生成完整证据")
            files.append(
                {
                    "file_id": f"F{slot['seq']:02d}",
                    "slot_id": slot["slot_id"],
                    "receipt_id": receipt["id"],
                    "name": slot["name"],
                    "filename": receipt["filename"],
                    "sha256": receipt["sha256"],
                    "size": receipt["size"],
                    "content_type": receipt.get("content_type", ""),
                    "content_base64": receipt["content_base64"],
                }
            )

        package_id = self._next_id(doc, "package")
        package = {
            "id": package_id,
            "package_no": f"EV-{package_id:06d}",
            "slip_id": slip["id"],
            "slip_no": slip["slip_no"],
            "observation_id": slip["observation_id"],
            "conclusion_id": slip.get("conclusion_id"),
            "conclusion_no": slip.get("conclusion_no", ""),
            "version": 1,
            "kind": PACKAGE_ORIGINAL,
            "title": f"{slip['slip_no']} 完整证据（原始收齐）",
            "based_on_package_id": None,
            "correction_id": None,
            "files": files,
            "file_count": len(files),
            "complete": True,
            "built_at": now_text(),
            "built_by": actor,
        }
        doc["packages"].append(package)
        slip["package_id"] = package_id
        slip["latest_package_id"] = package_id
        slip["status"] = SLIP_COMPLETE
        slip["updated_at"] = package["built_at"]
        slip["events"].append({
            "at": package["built_at"], "type": "附件收齐", "actor": actor,
            "detail": f"{len(files)} 件附件全部收件，生成唯一完整证据包 {package['package_no']}",
            "package_no": package["package_no"],
        })

        ledger = self._sync_ledger_locked(doc, slip, package=package, note="附件收齐，完整证据同步结论证据台账")
        return package, ledger

    def _sync_ledger_locked(
        self,
        doc: dict[str, Any],
        slip: dict[str, Any],
        *,
        package: dict[str, Any] | None = None,
        note: str = "附件收齐，完整证据同步结论证据台账",
    ) -> dict[str, Any] | None:
        """把收齐结果写入关联结论的证据台账（按附件单幂等 upsert）。"""
        target_conclusions: list[dict[str, Any]] = []
        if slip.get("conclusion_id"):
            conc = self._conclusion(slip["conclusion_id"])
            if conc:
                target_conclusions.append(conc)
        # 兜底：结论用「关联观测」字段指向本观测时也入台账。
        for row in store.rows("conclusion"):
            linked = str(row.get("关联观测", "")).strip()
            if linked and linked == str(slip["observation_id"]) and row not in target_conclusions:
                target_conclusions.append(row)

        if not target_conclusions:
            return None

        if package is None:
            package = self._package_by_id(doc, slip.get("latest_package_id") or slip.get("package_id"))
            if package is None:
                return None

        ledger = next((l for l in doc["ledger"] if l["slip_id"] == slip["id"]), None)
        ts = now_text()
        if ledger is None:
            ledger_id = self._next_id(doc, "ledger")
            primary = target_conclusions[0]
            ledger = {
                "id": ledger_id,
                "ledger_no": f"LED-{ledger_id:04d}",
                "conclusion_id": primary["id"],
                "conclusion_no": primary.get("结论编号", ""),
                "observation_id": slip["observation_id"],
                "slip_id": slip["id"],
                "slip_no": slip["slip_no"],
                "package_ids": [],
                "current_package_id": None,
                "adoption_id": None,
                "status": LEDGER_READY,
                "item_count": len(slip["items"]),
                "received_count": sum(1 for s in slip["items"] if s["status"] == SLOT_RECEIVED),
                "created_at": ts,
                "updated_at": ts,
                "history": [],
            }
            doc["ledger"].append(ledger)
            slip["ledger_id"] = ledger_id

        for conc in target_conclusions:
            # 一张附件单当前只挂一个主结论；多结论指向同一观测时各自留台账条目。
            existing = next(
                (l for l in doc["ledger"] if l["slip_id"] == slip["id"] and l["conclusion_id"] == conc["id"]),
                None,
            )
            if existing is None and conc["id"] != ledger["conclusion_id"]:
                lid = self._next_id(doc, "ledger")
                ledger = {
                    "id": lid,
                    "ledger_no": f"LED-{lid:04d}",
                    "conclusion_id": conc["id"],
                    "conclusion_no": conc.get("结论编号", ""),
                    "observation_id": slip["observation_id"],
                    "slip_id": slip["id"],
                    "slip_no": slip["slip_no"],
                    "package_ids": list(ledger["package_ids"]),
                    "current_package_id": ledger["current_package_id"],
                    "adoption_id": ledger.get("adoption_id"),
                    "status": LEDGER_READY,
                    "item_count": len(slip["items"]),
                    "received_count": ledger["received_count"],
                    "created_at": ts,
                    "updated_at": ts,
                    "history": list(ledger["history"]),
                }
                doc["ledger"].append(ledger)
                existing = ledger
            target = existing or ledger
            if package["id"] not in target["package_ids"]:
                target["package_ids"].append(package["id"])
            target["current_package_id"] = package["id"]
            target["status"] = LEDGER_READY
            target["received_count"] = sum(1 for s in slip["items"] if s["status"] == SLOT_RECEIVED)
            target["updated_at"] = ts
            target["history"].append({
                "at": ts, "type": "证据同步", "package_id": package["id"],
                "package_no": package["package_no"], "version": package["version"],
                "kind": package["kind"], "detail": note,
            })
        return ledger

    # ------------------------------------------------------------------ 同名更正提交
    def submit_correction(self, payload: dict[str, Any]) -> dict[str, Any]:
        obs = self._observation(payload.get("observation_id"))
        if obs is None:
            raise AttachmentError(f"原观测 {payload.get('observation_id')} 不存在，无法提交更正附件", status_code=404)
        files = normalize_files(payload.get("files"))
        if not files:
            single = payload if (payload.get("content") is not None or payload.get("content_base64")) else None
            if single is not None:
                files = normalize_files([single])
        if not files:
            raise AttachmentError("更正附件缺少内容")

        idem_key = str(payload.get("idempotency_key") or "").strip() or None
        with self._doc_tx() as (doc, _db):
            if idem_key:
                dup = next((c for c in doc["corrections"] if c.get("idempotency_key") == idem_key), None)
                if dup is not None:
                    return {"ok": True, "duplicate": True,
                            "message": f"更正提交 {dup['correction_no']} 已登记，沿用原提交",
                            "correction": self.correction_view(dup)}

            correction_id = self._next_id(doc, "correction")
            correction_no = f"COR-{correction_id:04d}"
            actor = str(payload.get("actor") or payload.get("operator") or "另一经办人").strip()
            conc = None
            if payload.get("conclusion_id") not in (None, ""):
                conc = self._conclusion(payload["conclusion_id"])
            ts = now_text()

            stored_files: list[dict[str, Any]] = []
            overlap_notes: list[str] = []
            for index, f in enumerate(files, start=1):
                file_record = {
                    "file_id": f"C{correction_id:02d}-{index:02d}",
                    "filename": f["filename"],
                    "sha256": f["sha256"],
                    "size": f["size"],
                    "content_type": f["content_type"],
                    "content_base64": encode_content(f["data"]),
                }
                # 核对同名：只标记与原单登记名称的关系，绝不回写槽位。
                same_slots: list[dict[str, Any]] = []
                for slip in doc["slips"]:
                    if slip["observation_id"] != obs["id"]:
                        continue
                    for slot in slip["items"]:
                        if slot["name"] == f["filename"] or slot.get("filename") == f["filename"]:
                            same_slots.append({
                                "slip_id": slip["id"], "slip_no": slip["slip_no"],
                                "slot_id": slot["slot_id"], "registered_name": slot["name"],
                                "slot_status": slot["status"],
                            })
                if same_slots:
                    file_record["same_name_slots"] = same_slots
                    for match in same_slots:
                        overlap_notes.append(
                            f"「{f['filename']}」与附件单 {match['slip_no']} 第槽位 "
                            f"{match['slot_id']}（{match['registered_name']}）同名；"
                            "更正件独立留存，原单槽位保持原收件，不被替换"
                        )
                        slip = self._find_slip(doc, match["slip_id"])
                        slip["updated_at"] = ts
                        slip["events"].append({
                            "at": ts, "type": "收到同名更正", "actor": actor,
                            "detail": f"独立更正提交 {correction_no} 含同名附件「{f['filename']}」；"
                                      f"原单 {match['slot_id']} 余件/原收件不变",
                            "correction_no": correction_no,
                        })
                stored_files.append(file_record)

            correction = {
                "id": correction_id,
                "correction_no": correction_no,
                "kind": "同名更正附件",
                "observation_id": obs["id"],
                "observation_snapshot": self._obs_snapshot(obs),
                "conclusion_id": conc["id"] if conc else None,
                "conclusion_no": conc.get("结论编号", "") if conc else "",
                "actor": actor,
                "reason": str(payload.get("reason") or payload.get("note") or "同名更正附件"),
                "idempotency_key": idem_key,
                "status": "已收件",
                "files": stored_files,
                "overlap_notes": overlap_notes,
                "created_at": ts,
            }
            doc["corrections"].append(correction)
            return {
                "ok": True,
                "duplicate": False,
                "message": f"更正提交 {correction_no} 已收件并核对原观测；"
                           + ("发现同名登记项，已隔离留存，未改动原单" if overlap_notes else "未影响任何附件单槽位"),
                "correction": self.correction_view(correction),
                "overlap_notes": overlap_notes,
            }

    def correction_view(self, correction: dict[str, Any], *, with_content: bool = False) -> dict[str, Any]:
        view = dict(correction)
        files: list[dict[str, Any]] = []
        for f in correction["files"]:
            file_view = self._public_file(f, with_content=with_content)
            if f.get("same_name_slots"):
                file_view["same_name_slots"] = f["same_name_slots"]
            files.append(file_view)
        view["files"] = files
        return view

    def list_corrections(self, *, observation_id: Any = None) -> list[dict[str, Any]]:
        doc = self._load_doc()
        items = doc["corrections"]
        if observation_id not in (None, ""):
            try:
                oid = int(observation_id)
            except (TypeError, ValueError):
                oid = observation_id
            items = [c for c in items if c["observation_id"] == oid]
        return [self.correction_view(c) for c in reversed(items)]

    def get_correction(self, correction_id: int, *, with_content: bool = True) -> dict[str, Any]:
        doc = self._load_doc()
        correction = next((c for c in doc["corrections"] if c["id"] == int(correction_id)), None)
        if correction is None:
            raise AttachmentError(f"更正提交 {correction_id} 不存在", status_code=404)
        return self.correction_view(correction, with_content=with_content)

    # ------------------------------------------------------------------ 更正版证据包
    def revise_package(
        self,
        package_id: int,
        *,
        correction_id: int | None = None,
        files: list[dict[str, Any]] | None = None,
        actor: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        with self._doc_tx() as (doc, _db):
            base = self._package_by_id(doc, package_id)
            if base is None:
                raise AttachmentError(f"证据包 {package_id} 不存在", status_code=404)
            slip = self._find_slip(doc, base["slip_id"])

            revision_files: list[dict[str, Any]] = []
            correction = None
            if correction_id is not None:
                correction = next((c for c in doc["corrections"] if c["id"] == int(correction_id)), None)
                if correction is None:
                    raise AttachmentError(f"更正提交 {correction_id} 不存在", status_code=404)
                if correction["observation_id"] != slip["observation_id"]:
                    raise AttachmentError("更正提交与附件单不属于同一条观测，不能生成更正版")
                for f in correction["files"]:
                    revision_files.append({
                        "filename": f["filename"], "data": base64.b64decode(f["content_base64"]),
                        "sha256": f["sha256"], "size": f["size"], "content_type": f.get("content_type", ""),
                        "correction_id": correction["id"],
                    })
            if files:
                revision_files.extend(normalize_files(files))
            if not revision_files:
                raise AttachmentError("补交更正版需要指定更正提交或上传更正文件")

            version = max((p["version"] for p in doc["packages"] if p["slip_id"] == slip["id"]), default=1) + 1
            merged = copy.deepcopy(base["files"])
            for rev in revision_files:
                target_index = next(
                    (i for i, f in enumerate(merged)
                     if f.get("name") == rev["filename"] or f.get("filename") == rev["filename"]),
                    None,
                )
                new_file = {
                    "file_id": f"F{version}v-{len(merged) + 1:02d}",
                    "slot_id": merged[target_index]["slot_id"] if target_index is not None else None,
                    "receipt_id": None,
                    "correction_id": rev.get("correction_id"),
                    "name": (merged[target_index]["name"] if target_index is not None else rev["filename"]),
                    "filename": rev["filename"],
                    "sha256": rev["sha256"],
                    "size": rev["size"],
                    "content_type": rev.get("content_type", ""),
                    "content_base64": encode_content(rev["data"]),
                    "revision_of": (merged[target_index]["sha256"] if target_index is not None else None),
                }
                if target_index is not None:
                    merged[target_index] = new_file
                else:
                    merged.append(new_file)

            package_id_new = self._next_id(doc, "package")
            ts = now_text()
            new_package = {
                "id": package_id_new,
                "package_no": f"EV-{package_id_new:06d}",
                "slip_id": slip["id"],
                "slip_no": slip["slip_no"],
                "observation_id": slip["observation_id"],
                "conclusion_id": slip.get("conclusion_id"),
                "conclusion_no": slip.get("conclusion_no", ""),
                "version": version,
                "kind": PACKAGE_CORRECTION,
                "title": f"{slip['slip_no']} 完整证据（更正版 v{version}）",
                "based_on_package_id": base["id"],
                "correction_id": correction["id"] if correction else None,
                "files": merged,
                "file_count": len(merged),
                "complete": True,
                "built_at": ts,
                "built_by": actor or "结论经办人",
                "note": note or "补交更正版：同名文件以更正内容替换，历史版本与已采用快照保留",
            }
            doc["packages"].append(new_package)
            slip["latest_package_id"] = new_package["id"]
            slip["updated_at"] = ts
            slip["events"].append({
                "at": ts, "type": "补交更正版", "actor": actor or "结论经办人",
                "detail": f"基于 {base['package_no']} 生成更正版 {new_package['package_no']}（v{version}）",
                "package_no": new_package["package_no"],
            })
            ledger = self._sync_ledger_locked(
                doc, slip, package=new_package, note=f"补交更正版 {new_package['package_no']}（v{version}）"
            )
            return {
                "ok": True,
                "message": f"已生成更正版完整证据 {new_package['package_no']}（v{version}）；原证据与审核采用快照不变",
                "package": self.package_view(new_package, with_content=True),
                "base_package": self.package_view(base),
                "ledger": ledger,
            }

    # ------------------------------------------------------------------ 证据包 / 台账查询
    @staticmethod
    def _package_by_id(doc: dict[str, Any], package_id: Any) -> dict[str, Any] | None:
        if package_id is None:
            return None
        return next((p for p in doc["packages"] if p["id"] == int(package_id)), None)

    def package_view(self, package: dict[str, Any] | None, *, with_content: bool = False) -> dict[str, Any] | None:
        if package is None:
            return None
        view = {k: v for k, v in package.items() if k != "files"}
        view["files"] = [self._public_file(f, with_content=with_content) for f in package["files"]]
        return view

    def list_packages(
        self, *, conclusion_id: Any = None, observation_id: Any = None, slip_id: Any = None
    ) -> list[dict[str, Any]]:
        doc = self._load_doc()
        packages = doc["packages"]
        if slip_id not in (None, ""):
            packages = [p for p in packages if p["slip_id"] == int(slip_id)]
        if observation_id not in (None, ""):
            packages = [p for p in packages if p["observation_id"] == int(observation_id)]
        if conclusion_id not in (None, ""):
            packages = [p for p in packages if p.get("conclusion_id") == int(conclusion_id)]
        return [self.package_view(p) for p in reversed(packages)]

    def get_package(self, package_id: int, *, with_content: bool = True) -> dict[str, Any]:
        doc = self._load_doc()
        package = self._package_by_id(doc, package_id)
        if package is None:
            raise AttachmentError(f"证据包 {package_id} 不存在", status_code=404)
        return self.package_view(package, with_content=with_content)

    def package_file_content(self, package_id: int, file_ref: str) -> tuple[bytes, str, str]:
        doc = self._load_doc()
        package = self._package_by_id(doc, package_id)
        if package is None:
            raise AttachmentError(f"证据包 {package_id} 不存在", status_code=404)
        return self._file_content(package["files"], file_ref)

    def receipt_content(self, receipt_id: int) -> tuple[bytes, str, str]:
        doc = self._load_doc()
        receipt = next((r for r in doc["receipts"] if r["id"] == int(receipt_id)), None)
        if receipt is None:
            raise AttachmentError(f"上传回执 {receipt_id} 不存在", status_code=404)
        data = base64.b64decode(receipt["content_base64"])
        return data, receipt["filename"], receipt.get("content_type") or "application/octet-stream"

    def correction_file_content(self, correction_id: int, file_ref: str) -> tuple[bytes, str, str]:
        correction = self.get_correction(correction_id, with_content=True)
        # get_correction 的 view 已去掉内容，直接从文档取原始记录
        doc = self._load_doc()
        raw = next(c for c in doc["corrections"] if c["id"] == int(correction_id))
        return self._file_content(raw["files"], file_ref)

    @staticmethod
    def _file_content(files: list[dict[str, Any]], file_ref: str) -> tuple[bytes, str, str]:
        target = None
        for f in files:
            if str(f.get("file_id")) == str(file_ref) or str(f.get("name")) == str(file_ref) or str(f.get("filename")) == str(file_ref):
                target = f
                break
        if target is None and file_ref.isdigit():
            idx = int(file_ref) - 1
            if 0 <= idx < len(files):
                target = files[idx]
        if target is None:
            raise AttachmentError(f"证据文件 {file_ref} 不存在", status_code=404)
        return (
            base64.b64decode(target["content_base64"]),
            target.get("filename", target.get("name", "附件")),
            target.get("content_type") or "application/octet-stream",
        )

    def list_ledger(self, *, conclusion_id: Any = None, observation_id: Any = None) -> list[dict[str, Any]]:
        doc = self._load_doc()
        entries = doc["ledger"]
        if conclusion_id not in (None, ""):
            entries = [l for l in entries if l["conclusion_id"] == int(conclusion_id)]
        if observation_id not in (None, ""):
            entries = [l for l in entries if l["observation_id"] == int(observation_id)]
        result = []
        for entry in reversed(entries):
            view = dict(entry)
            view["current_package"] = self.package_view(
                self._package_by_id(doc, entry.get("current_package_id"))
            )
            view["packages"] = [
                self.package_view(self._package_by_id(doc, pid))
                for pid in entry.get("package_ids", [])
            ]
            result.append(view)
        return result

    def conclusion_evidence(self, conclusion_id: int) -> dict[str, Any]:
        conclusion = self._conclusion(conclusion_id)
        if conclusion is None:
            raise AttachmentError(f"实验结论 {conclusion_id} 不存在", status_code=404)
        doc = self._load_doc()
        ledger = self.list_ledger(conclusion_id=conclusion_id)
        adoptions = [
            self.adoption_view(a)
            for a in reversed(doc["adoptions"])
            if a["conclusion_id"] == int(conclusion_id)
        ]
        linked_slips = [
            self.slip_view(s, doc=doc) for s in doc["slips"]
            if s.get("conclusion_id") == int(conclusion_id)
            or str(conclusion.get("关联观测", "")).strip() == str(s["observation_id"])
        ]
        return {
            "conclusion": conclusion,
            "ledger": ledger,
            "adoptions": adoptions,
            "slips": linked_slips,
            "ready": self._conclusion_ready_locked(doc, conclusion)["ready"],
            "blocked_reasons": self._conclusion_ready_locked(doc, conclusion)["reasons"],
        }

    def _conclusion_ready_locked(self, doc: dict[str, Any], conclusion: dict[str, Any]) -> dict[str, Any]:
        cid = conclusion["id"]
        linked = [
            s for s in doc["slips"]
            if s.get("conclusion_id") == cid
            or str(conclusion.get("关联观测", "")).strip() == str(s["observation_id"])
        ]
        reasons: list[str] = []
        if not linked:
            return {"ready": False, "reasons": ["该结论尚未关联任何观测附件单"]}
        for slip in linked:
            pending = [s for s in slip["items"] if s["status"] != SLOT_RECEIVED]
            if pending or slip["status"] != SLIP_COMPLETE or not slip.get("package_id"):
                names = "、".join(f"第{s['seq']}件「{s['name']}」" for s in pending) or "完整证据包未生成"
                reasons.append(f"附件单 {slip['slip_no']} 未收齐（{names}）")
        return {"ready": not reasons, "reasons": reasons}

    # ------------------------------------------------------------------ 审核采用快照
    def audit_conclusion(self, conclusion: dict[str, Any], *, actor: str = "结论经办人") -> dict[str, Any]:
        """结论审核的领域入口：校验完整证据并固化采用快照。幂等复用首次采用。"""
        with self._doc_tx() as (doc, _db):
            cid = int(conclusion["id"])
            existing = next((a for a in doc["adoptions"] if a["conclusion_id"] == cid), None)
            if existing is not None:
                return copy.deepcopy(existing)

            readiness = self._conclusion_ready_locked(doc, conclusion)
            if not readiness["ready"]:
                raise AttachmentError("结论审核只能使用完整证据：" + "；".join(readiness["reasons"]))

            linked = [
                s for s in doc["slips"]
                if s.get("conclusion_id") == cid
                or str(conclusion.get("关联观测", "")).strip() == str(s["observation_id"])
            ]
            snapshot_packages: list[dict[str, Any]] = []
            ledger_ids: list[int] = []
            primary_package = None
            for slip in linked:
                # 审核前确保台账已同步到当前最新完整包（含可能的更正版）。
                self._sync_ledger_locked(doc, slip)
                pkg = self._package_by_id(doc, slip.get("latest_package_id") or slip.get("package_id"))
                if pkg is None:
                    raise AttachmentError(f"附件单 {slip['slip_no']} 缺少完整证据包，不能审核")
                snapshot_packages.append(copy.deepcopy(pkg))
                # 取本结论对应的台账条目（一张单可能因「关联观测」被多个结论台账收录）。
                own_ledger = next(
                    (l for l in doc["ledger"]
                     if l["slip_id"] == slip["id"] and l["conclusion_id"] == cid),
                    None,
                )
                if own_ledger is not None:
                    ledger_ids.append(own_ledger["id"])
                if primary_package is None:
                    primary_package = pkg

            adoption_id = self._next_id(doc, "adoption")
            ts = now_text()
            adoption = {
                "id": adoption_id,
                "adoption_no": f"ADOPT-{adoption_id:04d}",
                "conclusion_id": cid,
                "conclusion_no": conclusion.get("结论编号", ""),
                "actor": actor or "结论经办人",
                "adopted_at": ts,
                "package_id": primary_package["id"],
                "package_no": primary_package["package_no"],
                "version": primary_package["version"],
                "kind": primary_package["kind"],
                "slip_ids": [p["slip_id"] for p in snapshot_packages],
                "ledger_ids": ledger_ids,
                "packages": snapshot_packages,
                "note": "结论审核采用的完整证据不可变快照；此后补交的更正版不会改写本记录",
            }
            doc["adoptions"].append(adoption)
            for lid in ledger_ids:
                ledger = next((l for l in doc["ledger"] if l["id"] == lid), None)
                if ledger is not None:
                    ledger["adoption_id"] = adoption_id
                    ledger["updated_at"] = ts
                    ledger["history"].append({
                        "at": ts, "type": "结论审核采用", "adoption_no": adoption["adoption_no"],
                        "package_id": ledger.get("current_package_id"),
                        "detail": f"结论审核通过，采用 {adoption['adoption_no']} 固化证据快照",
                    })
            return copy.deepcopy(adoption)

    def adoption_view(self, adoption: dict[str, Any], *, with_content: bool = False) -> dict[str, Any]:
        view = {k: v for k, v in adoption.items() if k != "packages"}
        view["packages"] = [self.package_view(p, with_content=with_content) for p in adoption.get("packages", [])]
        return view

    def list_adoptions(self, *, conclusion_id: Any = None) -> list[dict[str, Any]]:
        doc = self._load_doc()
        items = doc["adoptions"]
        if conclusion_id not in (None, ""):
            items = [a for a in items if a["conclusion_id"] == int(conclusion_id)]
        return [self.adoption_view(a) for a in reversed(items)]

    def get_adoption(self, adoption_id: int) -> dict[str, Any]:
        doc = self._load_doc()
        adoption = next((a for a in doc["adoptions"] if a["id"] == int(adoption_id)), None)
        if adoption is None:
            raise AttachmentError(f"审核采用记录 {adoption_id} 不存在", status_code=404)
        return self.adoption_view(adoption, with_content=True)

    def adoption_file_content(self, adoption_id: int, file_ref: str) -> tuple[bytes, str, str]:
        doc = self._load_doc()
        adoption = next((a for a in doc["adoptions"] if a["id"] == int(adoption_id)), None)
        if adoption is None:
            raise AttachmentError(f"审核采用记录 {adoption_id} 不存在", status_code=404)
        for pkg in adoption["packages"]:
            try:
                return self._file_content(pkg["files"], file_ref)
            except AttachmentError:
                continue
        raise AttachmentError(f"采用证据文件 {file_ref} 不存在", status_code=404)

    # ------------------------------------------------------------------ 观测行摘要
    def annotate_observations(self, rows: list[dict[str, Any]]) -> None:
        """给观测列表行附加附件单进度摘要（只读，不改动持久化记录）。"""
        if not rows:
            return
        doc = self._load_doc()
        corrections_by_obs: dict[Any, int] = {}
        for c in doc["corrections"]:
            corrections_by_obs[c["observation_id"]] = corrections_by_obs.get(c["observation_id"], 0) + 1
        for row in rows:
            slip = next((s for s in doc["slips"] if s["observation_id"] == row.get("id")), None)
            if slip is None:
                row["attachment_summary"] = None
                continue
            received = sum(1 for s in slip["items"] if s["status"] == SLOT_RECEIVED)
            row["attachment_summary"] = {
                "slip_id": slip["id"],
                "slip_no": slip["slip_no"],
                "status": slip["status"],
                "item_count": len(slip["items"]),
                "received_count": received,
                "complete": slip["status"] == SLIP_COMPLETE,
                "package_id": slip.get("package_id"),
                "latest_package_id": slip.get("latest_package_id"),
                "conclusion_id": slip.get("conclusion_id"),
                "correction_count": corrections_by_obs.get(row.get("id"), 0),
            }


attachment_service = AttachmentService()

"""实验结论领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

「结论审核」在此扩展证据门禁：只能审核证据台账中已收齐的观测附件；
审核通过时由附件领域固化一份不可变采用快照（含文件内容），
之后补交更正版也能从原审核记录回查当时采用的证据。
"""
from __future__ import annotations

from typing import Any

from app.attachments import AttachmentError, attachment_service
from app.services.base import BaseModuleService
from app.store import store


class ConclusionService(BaseModuleService):
    MODULE = "conclusion"
    ENTITY = "实验结论"
    OPERATION_TERM = "结论审核"
    ACTION_HOLD = None
    LIST_FIELDS = ["结论编号", "关联方案", "结论摘要", "数据附件", "关联观测", "负责人", "附注"]
    REQUIRED_FIELDS = ["结论编号", "关联方案", "结论摘要"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"结论审核": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(self, entry_id: int, action: str, actor: str | None = None):
        if action != "结论审核":
            return super().run_action(entry_id, action, actor=actor)
        return self._audit_with_evidence(entry_id, actor or "结论经办人")

    def _audit_with_evidence(self, entry_id: int, actor: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 已审核且已有采用快照：重复点击不生成第二份采用记录，直接回原结论。
        if entry.get("adoption_id") and entry.get("status") == "已确认":
            adoption = None
            try:
                adoption = attachment_service.get_adoption(int(entry["adoption_id"]))
            except AttachmentError:
                adoption = None
            label = adoption["adoption_no"] if adoption else entry.get("adoption_no", "")
            return entry, f"实验结论已审核，原采用证据 {label} 仍可在证据台账回查"

        # 证据门禁 + 固化采用快照（附件领域独立事务，幂等复用首次采用）。
        try:
            adoption = attachment_service.audit_conclusion(entry, actor=actor)
        except AttachmentError as exc:
            return None, exc.message

        # 落结论状态与采用戳记，沿用基类状态流转与 after_action 副作用。
        with store.edit(self.MODULE):
            target = store.find(self.MODULE, entry_id)
            if target is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            target["status"] = self.ACTION_RULES["结论审核"]
            target["pending"] = False
            target["abnormal"] = False
            target["adoption_id"] = adoption["id"]
            target["adoption_no"] = adoption["adoption_no"]
            target["adopted_package_id"] = adoption["package_id"]
            target["adopted_package_no"] = adoption["package_no"]
            target["adopted_evidence_version"] = adoption["version"]
            target["adopted_evidence_kind"] = adoption["kind"]
            target["audited_at"] = adoption["adopted_at"]
            self.after_action(target, "结论审核")
            message = (
                f"{self.ENTITY}已结论审核；采用完整证据 {adoption['package_no']}"
                f"（v{adoption['version']}·{adoption['kind']}），采用快照 {adoption['adoption_no']} 已固化可回查"
            )
            return target, message

    def after_action(self, entry, action):
        if action == "结论审核" and entry.get("status") == "已确认":
            pref = entry.get("关联方案", "")
            for row in store.rows("protocol"):
                if row.get("方案编号") == pref:
                    row["附注"] = (row.get("附注", "") + " [已被结论锁定]").strip()
                break

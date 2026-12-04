"""观测记录领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class ObservationService(BaseModuleService):
    MODULE = "observation"
    ENTITY = "观测记录"
    OPERATION_TERM = "记录确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["观测时间", "观测指标", "测量数值", "仪器编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["观测时间", "观测指标", "测量数值"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def list_entries(self, **kwargs):
        items, total = super().list_entries(**kwargs)
        from app.attachments import attachment_service

        attachment_service.annotate_observations(items)
        return items, total

    def get_entry(self, entry_id: int):
        entry = super().get_entry(entry_id)
        if entry is not None:
            from app.attachments import attachment_service

            attachment_service.annotate_observations([entry])
        return entry

    def after_create(self, entry):
        from app.store import store
        inst_id = entry.get("仪器编号", "")
        for row in store.rows("instrument"):
            if row.get("仪器名称", "") == inst_id:
                if row.get("校准日期", "") < entry.get("观测时间", ""):
                    entry["abnormal"] = True
                    dr = store.rows("deviation")
                    did = max((int(r.get("id", 0)) for r in dr), default=0) + 1
                    dr.append({"id": did, "偏差描述": f"仪器{inst_id}校准过期后仍在使用",
                        "发现时间": entry.get("观测时间"), "影响评估": "数据可信度下降",
                        "纠正措施": "重新校准后复测", "负责人": entry.get("负责人", ""),
                        "附注": "", "status": "草稿", "pending": True, "abnormal": False})
                break

"""端到端场景：观测附件单断线续收、同名更正隔离、幂等完整证据、
结论审核采用完整证据、更正版补交后旧采用证据仍可回查。

直接走 HTTP（FastAPI TestClient），与验收脚本的调用方式一致。
"""
from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def post(path: str, body: dict | None = None):
    response = client.post(path, json=body or {})
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


def get(path: str):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code, response.text)
    return response.json()


def create_observation(label: str = "附件场景观测") -> int:
    data = post("/api/observation", {"values": {
        "观测时间": "2026-12-04 09:30",
        "观测指标": f"{label}-指标",
        "测量数值": "12.3",
        "仪器编号": "INST-ATT-1",
        "负责人": "记录员甲",
        "附注": label,
    }})
    assert data["ok"], data
    return data["entry"]["id"]


def create_conclusion(code: str) -> int:
    data = post("/api/conclusion", {"values": {
        "结论编号": code,
        "关联方案": "PROT-0001",
        "结论摘要": "附件证据链验收结论",
        "数据附件": "",
        "负责人": "结论经办人",
        "附注": "",
    }})
    assert data["ok"], data
    return data["entry"]["id"]


def test_full_resume_correction_audit_and_lookback():
    obs_id = create_observation()
    conc_id = create_conclusion("CONC-ATT-E2E-1")

    # 1) 结论经办人登记两件附件的观测附件清单（原单），关联结论。
    created = post("/api/observation-attachments/slips", {
        "observation_id": obs_id,
        "conclusion_id": conc_id,
        "registered_by": "结论经办人",
        "title": "一笔观测两件附件清单",
        "items": [
            {"name": "观测原图-甲.txt", "note": "第一件"},
            {"name": "观测数据表-乙.txt", "note": "第二件"},
        ],
    })
    assert created["ok"], created
    slip = created["slip"]
    slip_id = slip["id"]
    assert slip["slip_no"].startswith("OBS-ATT-")
    assert slip["item_count"] == 2
    assert slip["received_count"] == 0
    slot_a, slot_b = slip["items"]
    assert slot_a["slot_id"] == "slot-1" and slot_b["slot_id"] == "slot-2"

    # 观测列表已带附件单进度摘要。
    obs_rows = get(f"/api/observation?size=200")["items"]
    row = next(r for r in obs_rows if r["id"] == obs_id)
    assert row["attachment_summary"]["slip_id"] == slip_id
    assert row["attachment_summary"]["received_count"] == 0

    # 2) 收到第一件后断线：第一件回执持久化。
    part1 = post(f"/api/observation-attachments/slips/{slip_id}/receive", {
        "slot_id": slot_a["slot_id"],
        "actor": "结论经办人",
        "filename": "观测原图-甲.txt",
        "content_base64": b64("ORIGINAL-PART-A"),
        "idempotency_key": "part-a-attempt-1",
    })
    assert part1["ok"], part1
    assert part1["duplicate"] is False
    receipt_a = part1["receipt"]
    assert receipt_a["receipt_no"].startswith("RCP-")
    assert receipt_a["verified"] is True
    assert receipt_a["observation_verified"]["observation_id"] == obs_id
    assert receipt_a["sha256"] == __import__("hashlib").sha256(b"ORIGINAL-PART-A").hexdigest()

    # 3) 刷新后按原单/按观测恢复：已收部分仍在原单上，余件仍是 slot-2。
    refreshed = get(f"/api/observation-attachments/slips/{slip_id}")["slip"]
    assert refreshed["received_count"] == 1
    assert refreshed["items"][0]["status"] == "已收件"
    assert refreshed["items"][0]["receipt"]["receipt_no"] == receipt_a["receipt_no"]
    assert refreshed["items"][1]["status"] == "待收件"
    resume = post(f"/api/observation-attachments/slips/{slip_id}/resume", {})
    assert resume["ok"]
    assert [s["slot_id"] for s in resume["next_pending"]] == ["slot-2"]
    by_obs = get(f"/api/observation-attachments/observations/{obs_id}/slip")["slip"]
    assert by_obs["id"] == slip_id

    # 4) 另一个人给同一条观测提交同名更正附件（复用余件名称），走独立更正通道。
    correction = post("/api/observation-attachments/corrections", {
        "observation_id": obs_id,
        "actor": "另一个人",
        "reason": "同名更正附件（乙件）",
        "idempotency_key": "correction-b-key-1",
        "files": [{
            "filename": "观测数据表-乙.txt",
            "content_base64": b64("CORRECTION-PART-B"),
        }],
    })
    assert correction["ok"], correction
    corr_id = correction["correction"]["id"]
    assert correction["overlap_notes"], "应识别出与原单登记名称同名"
    same = correction["correction"]["files"][0]["same_name_slots"]
    assert any(m["slot_id"] == "slot-2" and m["slip_id"] == slip_id for m in same)

    # 同名更正不得替换原单余件。
    after_corr = get(f"/api/observation-attachments/slips/{slip_id}")["slip"]
    pending_b = after_corr["items"][1]
    assert pending_b["status"] == "待收件"
    assert pending_b["receipt_id"] is None

    # 更正提交幂等：同一幂等键不产生第二份更正。
    correction_dup = post("/api/observation-attachments/corrections", {
        "observation_id": obs_id, "actor": "另一个人",
        "idempotency_key": "correction-b-key-1",
        "files": [{"filename": "观测数据表-乙.txt", "content_base64": b64("CORRECTION-PART-B")}],
    })
    assert correction_dup["duplicate"] is True
    assert correction_dup["correction"]["id"] == corr_id

    # 5) 恢复原单，续交剩余一件（原始内容，不是更正件）。
    part2 = post(f"/api/observation-attachments/slips/{slip_id}/receive", {
        "slot_id": "slot-2",
        "actor": "结论经办人",
        "filename": "观测数据表-乙.txt",
        "content_base64": b64("ORIGINAL-PART-B"),
        "idempotency_key": "part-b-attempt-1",
    })
    assert part2["ok"], part2
    assert part2["duplicate"] is False
    package = part2["package"]
    assert package is not None and package["version"] == 1 and package["file_count"] == 2
    assert package["kind"] == "原始收齐"
    assert part2["ledger"]["conclusion_id"] == conc_id
    assert part2["ledger"]["current_package_id"] == package["id"]

    # 证据包内容确为两件原始附件（乙是 ORIGINAL，而非更正内容）。
    pkg_detail = get(f"/api/observation-attachments/packages/{package['id']}")["package"]
    contents = {f["filename"]: base64.b64decode(f["content_base64"]) for f in pkg_detail["files"]}
    assert contents["观测原图-甲.txt"] == b"ORIGINAL-PART-A"
    assert contents["观测数据表-乙.txt"] == b"ORIGINAL-PART-B"

    # 6) 重复完成第二部分 / 重复收件：只产生一份可用完整证据。
    replay_same_slot = post(f"/api/observation-attachments/slips/{slip_id}/receive", {
        "slot_id": "slot-2",
        "actor": "结论经办人",
        "filename": "观测数据表-乙.txt",
        "content_base64": b64("ORIGINAL-PART-B"),
        "idempotency_key": "part-b-attempt-1",
    })
    assert replay_same_slot["duplicate"] is True
    assert replay_same_slot["receipt"]["id"] == part2["receipt"]["id"]

    # 同槽位不同内容试图替换 → 拒绝。
    replace_attempt = post(f"/api/observation-attachments/slips/{slip_id}/receive", {
        "slot_id": "slot-2",
        "filename": "观测数据表-乙.txt",
        "content_base64": b64("EVIL-REPLACEMENT"),
    })
    assert replace_attempt["ok"] is False
    assert "不能被替换" in replace_attempt["message"]

    complete1 = post(f"/api/observation-attachments/slips/{slip_id}/complete", {"actor": "结论经办人"})
    assert complete1["ok"] and complete1["already_complete"] is True
    assert complete1["package"]["id"] == package["id"]
    complete2 = post(f"/api/observation-attachments/slips/{slip_id}/complete", {})
    assert complete2["package"]["id"] == package["id"]

    packages = get(f"/api/observation-attachments/packages?slip_id={slip_id}")["items"]
    assert len(packages) == 1
    slip_after = get(f"/api/observation-attachments/slips/{slip_id}")["slip"]
    assert slip_after["status"] == "已收齐"
    assert len(slip_after["receipt_ids"]) == 2 if "receipt_ids" in slip_after else True

    # 7) 没有完整证据的结论不能审核。
    empty_conc = create_conclusion("CONC-ATT-EMPTY")
    blocked = post(f"/api/conclusion/{empty_conc}/actions", {"action": "结论审核", "actor": "结论经办人"})
    assert blocked["ok"] is False
    assert "完整证据" in blocked["message"]
    empty_row = get(f"/api/conclusion/{empty_conc}")
    assert empty_row["status"] == "草稿"

    # 8) 结论页核对并审核：只能使用上面那份完整证据。
    audit = post(f"/api/conclusion/{conc_id}/actions", {
        "action": "结论审核", "actor": "结论经办人",
    })
    assert audit["ok"], audit
    assert "ADOPT-" in audit["message"]
    conc_row = get(f"/api/conclusion/{conc_id}")
    assert conc_row["status"] == "已确认"
    adoption_id = conc_row["adoption_id"]
    assert conc_row["adopted_package_id"] == package["id"]
    assert conc_row["adopted_evidence_version"] == 1

    # 重复审核不生成第二份采用记录。
    audit_again = post(f"/api/conclusion/{conc_id}/actions", {"action": "结论审核"})
    assert audit_again["ok"]
    adoptions = get(f"/api/observation-attachments/adoptions?conclusion_id={conc_id}")["items"]
    assert len(adoptions) == 1

    # 9) 旧记录打开其原先采用的证据：快照是原始两件。
    adoption = get(f"/api/observation-attachments/adoptions/{adoption_id}")["adoption"]
    assert adoption["package_no"] == package["package_no"]
    assert adoption["version"] == 1
    adopted_files = adoption["packages"][0]["files"]
    adopted_b = next(f for f in adopted_files if f["name"] == "观测数据表-乙.txt")
    assert base64.b64decode(adopted_b["content_base64"]) == b"ORIGINAL-PART-B"
    content_resp = client.get(
        f"/api/observation-attachments/adoptions/{adoption_id}/files/{adopted_b['file_id']}/content"
    )
    assert content_resp.status_code == 200
    assert content_resp.content == b"ORIGINAL-PART-B"
    assert "filename*=UTF-8''" in content_resp.headers["content-disposition"]

    # 10) 审核后补交更正版（用此前的同名更正提交生成 v2）。
    revise = post(f"/api/observation-attachments/packages/{package['id']}/revise", {
        "correction_id": corr_id,
        "actor": "结论经办人",
        "note": "审核后补交更正版",
    })
    assert revise["ok"], revise
    pkg_v2 = revise["package"]
    assert pkg_v2["version"] == 2 and pkg_v2["kind"] == "更正版"
    v2_b = next(f for f in pkg_v2["files"] if f["name"] == "观测数据表-乙.txt")
    assert base64.b64decode(v2_b["content_base64"]) == b"CORRECTION-PART-B"
    v2_a = next(f for f in pkg_v2["files"] if f["name"] == "观测原图-甲.txt")
    assert base64.b64decode(v2_a["content_base64"]) == b"ORIGINAL-PART-A"

    evidence = get(f"/api/conclusion/{conc_id}/evidence")
    assert evidence["ledger"][0]["current_package_id"] == pkg_v2["id"]
    assert evidence["adoptions"][0]["id"] == adoption_id
    assert evidence["ready"] is True

    # 11) 更正版之后，旧审核记录仍打开 v1 原先采用的证据。
    old_adoption = get(f"/api/observation-attachments/adoptions/{adoption_id}")["adoption"]
    old_b = next(f for f in old_adoption["packages"][0]["files"] if f["name"] == "观测数据表-乙.txt")
    assert base64.b64decode(old_b["content_base64"]) == b"ORIGINAL-PART-B"
    old_content = client.get(
        f"/api/observation-attachments/adoptions/{adoption_id}/files/{old_b['file_id']}/content"
    )
    assert old_content.content == b"ORIGINAL-PART-B"
    conc_row_after = get(f"/api/conclusion/{conc_id}")
    assert conc_row_after["adopted_package_id"] == package["id"]
    assert conc_row_after["adopted_evidence_version"] == 1


def test_multipart_receive_and_content_route():
    obs_id = create_observation("multipart观测")
    slip = post("/api/observation-attachments/slips", {
        "observation_id": obs_id,
        "items": [{"name": "mp-附件.txt"}],
        "registered_by": "结论经办人",
    })["slip"]
    response = client.post(
        f"/api/observation-attachments/slips/{slip['id']}/receive",
        files={"file": ("mp-附件.txt", b"MULTIPART-BYTES", "text/plain")},
        data={"slot_id": "slot-1", "actor": "上传员"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"], data
    assert data["package"] is not None
    rid = data["receipt"]["id"]
    content = client.get(f"/api/observation-attachments/receipts/{rid}/content")
    assert content.status_code == 200
    assert content.content == b"MULTIPART-BYTES"


def test_content_hash_mismatch_rejected():
    obs_id = create_observation("哈希核对观测")
    slip = post("/api/observation-attachments/slips", {
        "observation_id": obs_id,
        "items": [{"name": "hash.txt"}],
    })["slip"]
    bad = post(f"/api/observation-attachments/slips/{slip['id']}/receive", {
        "slot_id": "slot-1",
        "filename": "hash.txt",
        "content_base64": b64("hello"),
        "sha256": "0" * 64,
    })
    assert bad["ok"] is False
    assert "哈希" in bad["message"]


@pytest.mark.parametrize("path", [
    "/api/observation-attachments/slips/99999",
    "/api/observation-attachments/packages/99999",
    "/api/observation-attachments/adoptions/99999",
    "/api/observation-attachments/receipts/99999/slip",
])
def test_missing_resources_404(path):
    assert client.get(path).status_code == 404


def test_receipt_recovers_original_slip():
    obs_id = create_observation("回执恢复观测")
    slip = post("/api/observation-attachments/slips", {
        "observation_id": obs_id,
        "items": [{"name": "恢复件.txt"}],
    })["slip"]
    received = post(f"/api/observation-attachments/slips/{slip['id']}/receive", {
        "slot_id": "slot-1",
        "filename": "恢复件.txt",
        "content_base64": b64("RECOVER-ME"),
    })
    rid = received["receipt"]["id"]
    # 按上传回执恢复原单
    recovered = get(f"/api/observation-attachments/receipts/{rid}/slip")
    assert recovered["slip"]["id"] == slip["id"]
    assert recovered["slip"]["items"][0]["status"] == "已收件"
    assert recovered["receipt"]["receipt_no"] == received["receipt"]["receipt_no"]
    assert client.get(f"/api/observation-attachments/receipts/{rid}/content").content == b"RECOVER-ME"

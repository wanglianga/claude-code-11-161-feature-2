"""合作机构预拨与核销场景测试：定额补足法样例与全部边界演练。

运行：cd backend && .venv/bin/python -m pytest -q
"""
from __future__ import annotations

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["GRANT_DB_PATH"] = _tmp.name

from app.main import app  # noqa: E402
from app.seed import reset_database  # noqa: E402
from app.database import SessionLocal  # noqa: E402

client = TestClient(app)

FINANCE, BANK, ADMIN = 5, 6, 7
SUPERVISOR, PARTNER, VERIFIER = 8, 9, 10
AGREEMENT = 1          # 种子协议：批准 18000 / 未核销上限 12000 / 场地 / 2026-03
FUND_C = 3             # 种子基金 C：18000 场地
PLAN_IDS = (1, 2, 3)   # 三个计划各 6000


@pytest.fixture(autouse=True)
def reset():
    db = SessionLocal()
    reset_database(db)
    db.close()
    yield


def h(uid: int) -> dict:
    return {"X-User-Id": str(uid)}


# --------------------------------------------------------------- 辅助
def position() -> dict:
    return client.get(f"/api/partner/agreements/{AGREEMENT}",
                      headers=h(FINANCE)).json()["position"]


def advance(amount: int | None = None, outcome: str = "success",
            agreement: int = AGREEMENT, expect: int = 200) -> dict:
    body = {"sim_outcome": outcome}
    if amount is not None:
        body["amount_cents"] = amount
    r = client.post(f"/api/partner/agreements/{agreement}/advances",
                    headers=h(FINANCE), json=body)
    assert r.status_code == expect, r.text
    if expect != 200:
        return r.json()
    adv = r.json()
    r2 = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                     json={"payment_no": adv["payment_no"]})
    assert r2.status_code == 200
    adv["payment_status"] = r2.json()["status"]
    return adv


def make_voucher(no: str, amount: int, expect: int = 200) -> dict:
    r = client.post("/api/partner/vouchers", headers=h(PARTNER), json={
        "voucher_no": no, "issuer": "市文化馆", "total_amount_cents": amount,
        "issued_date": "2026-03-01"})
    assert r.status_code == expect, r.text
    return r.json()


def make_expense(amount: int, spent_date: str, plan_id: int | None = None,
                 vouchers: list | None = None, replaces_id: int | None = None,
                 agreement: int = AGREEMENT, expect: int = 200) -> dict:
    r = client.post("/api/partner/expenses", headers=h(PARTNER), json={
        "agreement_id": agreement, "purpose_code": "venue",
        "amount_cents": amount, "spent_date": spent_date,
        "payee": "市文化馆", "plan_id": plan_id, "replaces_id": replaces_id,
        "voucher_apps": vouchers or []})
    assert r.status_code == expect, r.text
    return r.json()


def verify(eid: int, expect: int = 200) -> dict:
    r = client.post(f"/api/partner/expenses/{eid}/verify", headers=h(VERIFIER),
                    json={})
    assert r.status_code == expect, r.text
    return r.json()


def return_expense(eid: int, note: str = "凭证不合格", expect: int = 200) -> dict:
    r = client.post(f"/api/partner/expenses/{eid}/return", headers=h(VERIFIER),
                    json={"note": note})
    assert r.status_code == expect, r.text
    return r.json()


def fund_c() -> dict:
    funds = client.get("/api/finance/funds", headers=h(FINANCE)).json()
    return next(f for f in funds if f["id"] == FUND_C)


def assert_conservation():
    rep = client.get("/api/finance/conservation", headers=h(FINANCE)).json()
    assert rep["all_balanced"] is True, rep


def assert_reconciliation(agreement: int = AGREEMENT):
    rec = client.get(f"/api/partner/agreements/{agreement}/reconciliation",
                     headers=h(FINANCE)).json()
    assert rec["all_balanced"] is True, rec
    return rec


# --------------------------------------------------------------- 1. 题目样例（定额补足法）
def test_float_sample_schedule_and_positions():
    """批准180/上限120，三笔60在第1/3/5日，前两笔第4日核销、后笔第6日核销：
    定额法第0日拨120、第4日再拨60共两次；第1~3日有60闲置。"""
    # 第0日：建议额=12000，一次拨足
    assert position()["quote_cents"] == 12000
    adv1 = advance(outcome="success")
    assert adv1["amount_cents"] == 12000 and adv1["payment_status"] == "success"
    pos = position()
    assert pos["advanced_cents"] == 12000 and pos["quote_cents"] == 0

    # 第1日支出 60：闲置 60（第1~3日有 60 元尚未使用）
    make_voucher("V-001", 6000)
    e1 = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                      vouchers=[{"voucher_no": "V-001", "amount_cents": 6000}])
    pos = position()
    assert pos["spent_cents"] == 6000 and pos["idle_cents"] == 6000

    # 第3日支出 60：未核销顶到上限 120，证据未交不能再拨
    make_voucher("V-002", 6000)
    e2 = make_expense(6000, "2026-03-04", PLAN_IDS[1],
                      vouchers=[{"voucher_no": "V-002", "amount_cents": 6000}])
    pos = position()
    assert pos["idle_cents"] == 0 and pos["unverified_cents"] == 12000
    assert pos["quote_cents"] == 0
    r = advance(expect=409)
    assert "额度" in r["detail"] or "无可拨" in r["detail"]

    # 第4日：前两笔凭证全部核销 -> 建议再拨 60（剩余批准总额只有 60）
    verify(e1["id"])
    verify(e2["id"])
    pos = position()
    assert pos["verified_cents"] == 12000 and pos["quote_cents"] == 6000

    # 核销不动基金、不产生第二笔银行支付
    assert fund_c()["paid_cents"] == 12000 and fund_c()["usable_cents"] == 6000
    assert len(client.get("/api/finance/payments", headers=h(FINANCE)).json()) == 1

    # 第4日再拨 60（第二次拨付）
    adv2 = advance(outcome="success")
    assert adv2["amount_cents"] == 6000

    # 第5日支出 60，第6日核销
    make_voucher("V-003", 6000)
    e3 = make_expense(6000, "2026-03-06", PLAN_IDS[2],
                      vouchers=[{"voucher_no": "V-003", "amount_cents": 6000}])
    verify(e3["id"])

    pos = position()
    assert pos["advanced_cents"] == 18000 and pos["verified_cents"] == 18000
    assert pos["unverified_cents"] == 0 and pos["idle_cents"] == 0
    assert pos["remaining_approved_cents"] == 0

    # 共两次预拨付款，没有第三笔付款
    advs = client.get(f"/api/partner/agreements/{AGREEMENT}/advances",
                      headers=h(FINANCE)).json()
    assert [a["amount_cents"] for a in advs] == [12000, 6000]
    assert len(client.get("/api/finance/payments", headers=h(FINANCE)).json()) == 2
    assert fund_c()["paid_cents"] == 18000
    assert_conservation()
    assert_reconciliation()


def test_unverified_limit_is_exposure_not_loss():
    """最高未核销 120 是敞口上限而非损失：已拨/已实支/已核销/闲置各自呈现。"""
    advance(outcome="success")
    make_voucher("V-001", 6000)
    make_expense(6000, "2026-03-02", PLAN_IDS[0],
                 vouchers=[{"voucher_no": "V-001", "amount_cents": 6000}])
    pos = position()
    # 未核销 12000 = 已拨 12000 - 已核销 0；其中 6000 已实支待核、6000 仍在手闲置
    assert pos["unverified_cents"] == 12000
    assert pos["pending_verify_cents"] == 6000
    assert pos["idle_cents"] == 6000
    assert pos["verified_cents"] == 0


# --------------------------------------------------------------- 2. 并发与额度守卫
def test_concurrent_advances_never_break_limit():
    """并发申请突破上限：同一时刻只有一笔在途，未核销上限原子守卫。"""
    # 新协议：批准 9000 / 上限 6000（基金 C 18000 足够）
    r = client.post("/api/partner/agreements", headers=h(SUPERVISOR), json={
        "project_id": 2, "partner_id": PARTNER, "purpose_code": "venue",
        "approved_total_cents": 9000, "unverified_limit_cents": 6000,
        "activity_start": "2026-03-01", "activity_end": "2026-03-31"})
    assert r.status_code == 200, r.text
    aid = r.json()["id"]

    def try_advance(_):
        return client.post(f"/api/partner/agreements/{aid}/advances",
                           headers=h(FINANCE),
                           json={"amount_cents": 6000, "sim_outcome": "success"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = [resp.status_code for resp in pool.map(try_advance, range(2))]
    assert sorted(codes) == [200, 409], codes

    det = client.get(f"/api/partner/agreements/{aid}", headers=h(FINANCE)).json()
    assert det["position"]["inflight_cents"] == 6000
    # 在途期间第三笔也被拒（未知付款先查原号，不当失败再拨）
    r = client.post(f"/api/partner/agreements/{aid}/advances",
                    headers=h(FINANCE), json={"amount_cents": 3000})
    assert r.status_code == 409
    # 查清成功后：未核销 6000 顶到上限，仍不可再拨
    advs = client.get(f"/api/partner/agreements/{aid}/advances",
                      headers=h(FINANCE)).json()
    client.post("/api/finance/payments/poll", headers=h(FINANCE),
                json={"payment_no": advs[0]["payment_no"]})
    det = client.get(f"/api/partner/agreements/{aid}", headers=h(FINANCE)).json()
    pos = det["position"]
    assert pos["advanced_cents"] == 6000 and pos["quote_cents"] == 0
    assert_conservation()


def test_advance_failed_releases_quota_and_fund():
    """预拨失败：份额释放回可用，额度恢复，可重新发起。"""
    adv = advance(outcome="failed")
    assert adv["payment_status"] == "failed"
    pos = position()
    assert pos["advanced_cents"] == 0 and pos["inflight_cents"] == 0
    assert pos["quote_cents"] == 12000
    assert fund_c()["usable_cents"] == 18000 and fund_c()["reserved_cents"] == 0
    adv2 = advance(outcome="success")
    assert adv2["payment_status"] == "success"
    assert_conservation()


def test_unknown_advance_poll_original_no_only():
    """未知预拨：继续占用、禁止重发；银行补登记后凭原号查清。"""
    adv = advance(outcome="unknown")
    pno = adv["payment_no"]
    polled = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                         json={"payment_no": pno}).json()
    assert polled["status"] == "unknown"
    assert position()["inflight_cents"] == 12000
    # 重发被拒
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/advances",
                    headers=h(FINANCE), json={"sim_outcome": "success"})
    assert r.status_code == 409
    # 银行补登记成功，凭原号再查
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": pno, "amount_cents": 12000, "declared_outcome": "success"})
    polled = client.post("/api/finance/payments/poll", headers=h(FINANCE),
                         json={"payment_no": pno}).json()
    assert polled["status"] == "success"
    pos = position()
    assert pos["advanced_cents"] == 12000 and pos["inflight_cents"] == 0
    assert_conservation()


# --------------------------------------------------------------- 3. 凭证
def test_voucher_double_use_and_cross_agreement_rejected():
    """同一凭证双用拦截：部分用于本项目须保可用余额，另一活动已核销部分不得重用。"""
    advance(outcome="success")  # 协议1 拨 12000，基金 C 余 6000
    make_voucher("V-DUP", 10000)
    x = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-DUP", "amount_cents": 6000}])
    # 第二笔想用 5000：余额仅 4000 -> 拒；改 4000 -> 成
    make_expense(5000, "2026-03-04", PLAN_IDS[1],
                 vouchers=[{"voucher_no": "V-DUP", "amount_cents": 5000}], expect=409)
    y = make_expense(5000, "2026-03-04", PLAN_IDS[1],
                     vouchers=[{"voucher_no": "V-DUP", "amount_cents": 4000}])
    # X 核销后该 6000 永久消耗；凭证可用 0
    verify(x["id"])
    v = [v for v in client.get("/api/partner/vouchers", headers=h(PARTNER)).json()
         if v["voucher_no"] == "V-DUP"][0]
    assert v["used_cents"] == 10000 and v["available_cents"] == 0

    # 另一协议（另一活动）想再用该凭证 -> 拒
    r = client.post("/api/partner/agreements", headers=h(SUPERVISOR), json={
        "project_id": 2, "partner_id": PARTNER, "purpose_code": "venue",
        "approved_total_cents": 6000, "unverified_limit_cents": 6000,
        "activity_start": "2026-03-01", "activity_end": "2026-03-31"})
    aid2 = r.json()["id"]
    advance(6000, agreement=aid2)
    make_expense(4000, "2026-03-03", None,
                 vouchers=[{"voucher_no": "V-DUP", "amount_cents": 4000}],
                 agreement=aid2, expect=409)

    # 退回 Y：占用释放回凭证可用余额，另一活动可用该余额
    return_expense(y["id"])
    v = [v for v in client.get("/api/partner/vouchers", headers=h(PARTNER)).json()
         if v["voucher_no"] == "V-DUP"][0]
    assert v["available_cents"] == 4000
    z = make_expense(4000, "2026-03-03", None,
                     vouchers=[{"voucher_no": "V-DUP", "amount_cents": 4000}],
                     agreement=aid2)
    verify(z["id"])
    assert_conservation()
    assert_reconciliation()
    assert_reconciliation(aid2)


def test_multi_voucher_one_expense_and_pending_until_complete():
    """一笔费用可由多张凭证支持；凭证未齐保实支待核，不自动当合规或零。"""
    advance(outcome="success")
    make_voucher("V-A", 3000)
    make_voucher("V-B", 3000)
    # 只贴一张 3000：覆盖不足，核销被拒，保实支待核
    e = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-A", "amount_cents": 3000}])
    assert e["covered_cents"] == 3000 and e["status"] == "reported"
    r = verify(e["id"], expect=409)
    assert "凭证未齐" in r["detail"]
    pos = position()
    assert pos["pending_verify_cents"] == 6000 and pos["verified_cents"] == 0
    # 补证第二张后核销通过
    r = client.post(f"/api/partner/expenses/{e['id']}/supplement",
                    headers=h(PARTNER),
                    json={"voucher_apps": [{"voucher_no": "V-B", "amount_cents": 3000}]})
    assert r.status_code == 200, r.text
    verify(e["id"])
    assert position()["verified_cents"] == 6000
    assert_conservation()


def test_duplicate_voucher_no_rejected():
    make_voucher("V-X", 1000)
    make_voucher("V-X", 2000, expect=409)


# --------------------------------------------------------------- 4. 退回与结清三路径
def test_return_paths_resubmit_replace_refund():
    """退回只撤核销资格：补证重审 / 换合格支出 / 退回款项三条结清路径。"""
    advance(outcome="success")
    make_voucher("V-1", 6000)
    make_voucher("V-2", 6000)
    make_voucher("V-3", 6000)
    a = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    b = make_expense(6000, "2026-03-04", PLAN_IDS[1],
                     vouchers=[{"voucher_no": "V-2", "amount_cents": 6000}])
    verify(a["id"])
    verify(b["id"])
    assert position()["verified_cents"] == 12000

    # 撤 B 的核销：已核销扣回、凭证释放、钱仍在供应商处（已拨不变）
    return_expense(b["id"], "发票抬头不符")
    pos = position()
    assert pos["verified_cents"] == 6000 and pos["returned_open_cents"] == 6000
    assert pos["advanced_cents"] == 12000
    v2 = [v for v in client.get("/api/partner/vouchers", headers=h(PARTNER)).json()
          if v["voucher_no"] == "V-2"][0]
    assert v2["available_cents"] == 6000

    # 路径一：补证后重新送核 -> 再核销
    r = client.post(f"/api/partner/expenses/{b['id']}/supplement",
                    headers=h(PARTNER),
                    json={"voucher_apps": [{"voucher_no": "V-2", "amount_cents": 6000}]})
    assert r.status_code == 200
    client.post(f"/api/partner/expenses/{b['id']}/resubmit", headers=h(PARTNER))
    verify(b["id"])
    assert position()["verified_cents"] == 12000

    # 再退回 B，走路径二：换合格支出 C 替代结清
    return_expense(b["id"], "期间不符")
    c = make_expense(6000, "2026-03-05", PLAN_IDS[1], replaces_id=b["id"],
                     vouchers=[{"voucher_no": "V-3", "amount_cents": 6000}])
    verify(c["id"])
    rows = client.get(f"/api/partner/agreements/{AGREEMENT}/expenses",
                      headers=h(FINANCE)).json()
    assert next(x for x in rows if x["id"] == b["id"])["status"] == "replaced"
    assert position()["verified_cents"] == 12000

    # 路径三：退回 C（撤核销），合作方退回款项结清
    return_expense(c["id"], "供应商同意退款")
    ret = client.post("/api/partner/returns", headers=h(PARTNER), json={
        "agreement_id": AGREEMENT, "amount_cents": 6000,
        "external_ref": "RET-001", "settles_expense_id": c["id"]})
    assert ret.status_code == 200, ret.text
    rid = ret.json()["id"]
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-001", "record_type": "refund", "amount_cents": 6000,
        "declared_outcome": "success", "note": "合作方退回到账"})
    r = client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    assert r.status_code == 200, r.text
    rows = client.get(f"/api/partner/agreements/{AGREEMENT}/expenses",
                      headers=h(FINANCE)).json()
    assert next(x for x in rows if x["id"] == c["id"])["status"] == "settled"
    pos = position()
    assert pos["returned_cents"] == 6000 and pos["unverified_cents"] == 0
    # 退款追原预拨资金来源：基金 C 已付 12000 -> 6000，可用回升
    assert fund_c()["paid_cents"] == 6000 and fund_c()["usable_cents"] == 12000
    assert fund_c()["refunded_cents"] == 6000
    assert_conservation()
    assert_reconciliation()


def test_over_plan_expense_flagged_returned_then_replaced():
    """实际支出超过计划：系统预核提示，核销员退回，合作方换合格支出结清。"""
    advance(outcome="success")
    make_voucher("V-OP", 8000)
    e = make_expense(8000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-OP", "amount_cents": 8000}])
    queue = client.get("/api/partner/review-queue", headers=h(VERIFIER)).json()
    item = next(x for x in queue if x["expense"]["id"] == e["id"])
    assert item["checks"]["over_plan"] is True
    assert item["plan"]["amount_cents"] == 6000
    # 核销员退回（超计划），合作方改登记 6000 替代
    return_expense(e["id"], "超过计划金额 6000，退回补正")
    make_voucher("V-OP2", 6000)
    c = make_expense(6000, "2026-03-02", PLAN_IDS[0], replaces_id=e["id"],
                     vouchers=[{"voucher_no": "V-OP2", "amount_cents": 6000}])
    verify(c["id"])
    rows = client.get(f"/api/partner/agreements/{AGREEMENT}/expenses",
                      headers=h(FINANCE)).json()
    assert next(x for x in rows if x["id"] == e["id"])["status"] == "replaced"
    assert position()["verified_cents"] == 6000
    assert_conservation()


# --------------------------------------------------------------- 5. 计划取消与终止
def test_plan_cancelled_money_out_then_settle_and_close():
    """计划取消但钱已拨：不能再用该计划登记；终止须责任人+截止；核清后结清。"""
    advance(outcome="success")
    r = client.post(f"/api/partner/plans/{PLAN_IDS[2]}/cancel",
                    headers=h(SUPERVISOR))
    assert r.status_code == 200
    # 已取消计划不能再登记支出
    make_voucher("V-1", 6000)
    make_expense(6000, "2026-03-06", PLAN_IDS[2],
                 vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}], expect=409)
    # 未核销 12000：终止必须登记责任人与截止说明
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/terminate",
                    headers=h(SUPERVISOR), json={})
    assert r.status_code == 409 and "责任人" in r.json()["detail"]
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/terminate",
                    headers=h(SUPERVISOR),
                    json={"responsible": "主管王督导", "deadline": "2026-04-15 前核清"})
    body = r.json()
    assert body["status"] == "terminating" and body["finalized"] is False
    assert any("未核销" in b for b in body["blockers"])
    # 待办期间停止新预拨
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/advances",
                    headers=h(FINANCE), json={"sim_outcome": "success"})
    assert r.status_code == 409
    # 合作方用其他计划登记并核销全部 12000 后结清
    e1 = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                      vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    make_voucher("V-2", 6000)
    e2 = make_expense(6000, "2026-03-04", PLAN_IDS[1],
                      vouchers=[{"voucher_no": "V-2", "amount_cents": 6000}])
    verify(e1["id"])
    verify(e2["id"])
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/terminate",
                    headers=h(SUPERVISOR), json={})
    assert r.json()["finalized"] is True and r.json()["status"] == "closed"
    assert_conservation()


# --------------------------------------------------------------- 6. 退款真实到账与追溯
def test_return_requires_real_arrival_and_traces_source():
    """每笔退回须有真实到账：查无记录/暂未知/金额不符均不得入账；重复流水幂等。"""
    advance(outcome="success")
    make_voucher("V-1", 6000)
    e = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    verify(e["id"])
    ret = client.post("/api/partner/returns", headers=h(PARTNER), json={
        "agreement_id": AGREEMENT, "amount_cents": 6000, "external_ref": "RET-X"})
    rid = ret.json()["id"]
    # 查无到账 -> 拒
    r = client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    assert r.status_code == 409 and "查无" in r.json()["detail"]
    # 暂未知 -> 拒，不当失败
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-X", "record_type": "refund", "amount_cents": 6000,
        "declared_outcome": "unknown"})
    r = client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    assert r.status_code == 409 and "暂未知" in r.json()["detail"]
    # 金额不符 -> 拒
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-X", "record_type": "refund", "amount_cents": 5000,
        "declared_outcome": "success"})
    r = client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    assert r.status_code == 409 and "不符" in r.json()["detail"]
    # 更正金额后确认：追原预拨资金来源还原基金 C
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-X", "record_type": "refund", "amount_cents": 6000,
        "declared_outcome": "success"})
    r = client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    assert r.status_code == 200
    assert fund_c()["paid_cents"] == 6000 and fund_c()["refunded_cents"] == 6000
    # 重复声明同一流水 -> 幂等拦截
    r = client.post("/api/partner/returns", headers=h(PARTNER), json={
        "agreement_id": AGREEMENT, "amount_cents": 6000, "external_ref": "RET-X"})
    assert r.status_code == 409
    assert_conservation()
    assert_reconciliation()


def test_unknown_refund_blocks_closing():
    """关项时尚有未知退款：已声明未确认的退款阻塞结清，确认后才可关闭。"""
    advance(outcome="success")
    make_voucher("V-1", 6000)
    e = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                     vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    verify(e["id"])
    client.post("/api/partner/returns", headers=h(PARTNER), json={
        "agreement_id": AGREEMENT, "amount_cents": 6000, "external_ref": "RET-C"})
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/terminate",
                    headers=h(SUPERVISOR),
                    json={"responsible": "主管王督导", "deadline": "2026-04-15"})
    body = r.json()
    assert body["finalized"] is False
    assert any("未知退款" in b for b in body["blockers"])
    # 银行确认到账 -> 财务确认 -> 再终止成功
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-C", "record_type": "refund", "amount_cents": 6000,
        "declared_outcome": "success"})
    rid = client.get("/api/partner/returns", headers=h(FINANCE)).json()[0]["id"]
    client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))
    r = client.post(f"/api/partner/agreements/{AGREEMENT}/terminate",
                    headers=h(SUPERVISOR), json={})
    assert r.json()["finalized"] is True and r.json()["status"] == "closed"
    assert_conservation()


# --------------------------------------------------------------- 7. 不垫资与角色分离
def test_no_self_funding():
    """登记支出超过在手预拨金即拒：预拨先行，不允许合作方自行垫资。"""
    advance(6000, outcome="success")
    make_voucher("V-1", 6000)
    make_expense(6000, "2026-03-02", PLAN_IDS[0],
                 vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    r = make_expense(100, "2026-03-03", PLAN_IDS[1], expect=409)
    assert "垫资" in r["detail"]


def test_role_separation():
    """主管/合作方/核销员/财务各司其职；合作方只见本机构数据。"""
    # 合作方不能拨付、不能核销、不能建协议
    assert client.post(f"/api/partner/agreements/{AGREEMENT}/advances",
                       headers=h(PARTNER), json={}).status_code == 403
    assert client.post("/api/partner/agreements", headers=h(PARTNER), json={
        "project_id": 2, "partner_id": PARTNER, "purpose_code": "venue",
        "approved_total_cents": 100, "unverified_limit_cents": 100,
        "activity_start": "2026-03-01", "activity_end": "2026-03-31"}).status_code == 403
    # 核销员不能建协议，主管不能登记支出，财务不能核销
    assert client.post("/api/partner/agreements", headers=h(VERIFIER), json={
        "project_id": 2, "partner_id": PARTNER, "purpose_code": "venue",
        "approved_total_cents": 100, "unverified_limit_cents": 100,
        "activity_start": "2026-03-01", "activity_end": "2026-03-31"}).status_code == 403
    assert client.post("/api/partner/expenses", headers=h(SUPERVISOR), json={
        "agreement_id": AGREEMENT, "purpose_code": "venue", "amount_cents": 100,
        "spent_date": "2026-03-02", "payee": "x"}).status_code == 403
    advance(100, outcome="success")
    make_voucher("V-R", 100)
    e = make_expense(100, "2026-03-02", None,
                     vouchers=[{"voucher_no": "V-R", "amount_cents": 100}])
    assert client.post(f"/api/partner/expenses/{e['id']}/verify",
                       headers=h(FINANCE), json={}).status_code == 403
    assert client.post(f"/api/partner/expenses/{e['id']}/verify",
                       headers=h(PARTNER), json={}).status_code == 403
    # 合作方只能看本机构协议（列表均为自己；越权访问他方概念不存在，但角色外不可见）
    mine = client.get("/api/partner/agreements", headers=h(PARTNER)).json()
    assert all(a["partner_id"] == PARTNER for a in mine)
    assert_conservation()


# --------------------------------------------------------------- 7.5 预拨付款不走费用退回
def test_advance_payment_cannot_use_expense_refund():
    """预拨付款若走费用退回会绕过协议计数器：必须拒绝，只能走合作方退款流程。"""
    adv = advance(outcome="success")
    r = client.post("/api/finance/refunds", headers=h(FINANCE), json={
        "payment_no": adv["payment_no"], "amount_cents": 1000, "reason": "误操作"})
    assert r.status_code == 409 and "预拨付款不走费用退回" in r.json()["detail"]
    # 计数器与基金层均未动
    assert position()["advanced_cents"] == 12000
    assert fund_c()["paid_cents"] == 12000 and fund_c()["refunded_cents"] == 0
    assert_conservation()


# --------------------------------------------------------------- 8. 逐层对账
def test_reconciliation_layers_after_mixed_flow():
    """基本基金账与合作方资金去向逐层对上：指令层/基金层/去向层/退款层。"""
    advance(outcome="success")
    make_voucher("V-1", 6000)
    e1 = make_expense(6000, "2026-03-02", PLAN_IDS[0],
                      vouchers=[{"voucher_no": "V-1", "amount_cents": 6000}])
    verify(e1["id"])
    # 合作方退回 6000（在手闲置部分：已拨 12000 - 已实支 6000）
    client.post("/api/partner/returns", headers=h(PARTNER), json={
        "agreement_id": AGREEMENT, "amount_cents": 6000, "external_ref": "RET-R"})
    client.post("/api/bank/records", headers=h(BANK), json={
        "ref_no": "RET-R", "record_type": "refund", "amount_cents": 6000,
        "declared_outcome": "success"})
    rid = client.get("/api/partner/returns", headers=h(FINANCE)).json()[0]["id"]
    client.post(f"/api/partner/returns/{rid}/confirm", headers=h(FINANCE))

    rec = assert_reconciliation()
    assert rec["fund_net_by_fund"] == [{"fund_id": FUND_C, "net_paid_cents": 6000}]
    pos = rec["position"]
    assert pos["advanced_cents"] == 12000 and pos["returned_cents"] == 6000
    assert pos["verified_cents"] == 6000 and pos["unverified_cents"] == 0
    # 基金层与协议层互证：基金 C 已付净额 = 净已拨
    assert fund_c()["paid_cents"] == 6000
    assert_conservation()

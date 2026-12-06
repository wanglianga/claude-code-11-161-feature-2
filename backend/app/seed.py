"""种子数据与重置：保证本地演练可反复从同一基线开始。"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .database import Base, engine
from .models import (
    ArrivalNotice, Commitment, Fund, PartnerAgreement, PartnerPlan, Project, User,
)

SEED_DATE = dt.date(2026, 1, 1)
SEED_END = dt.date(2026, 12, 31)

# 合作机构预拨样例基线（与题目样例一致，单位：分）
SAMPLE_APPROVED_TOTAL = 18000   # 已批准合格基金共 180 元
SAMPLE_UNVERIFIED_LIMIT = 12000  # 伙伴未核销预拨上限 120 元
SAMPLE_PLAN_AMOUNT = 6000        # 三项真实支出各 60 元
SAMPLE_ACTIVITY_START = dt.date(2026, 3, 1)
SAMPLE_ACTIVITY_END = dt.date(2026, 3, 31)


def reset_database(db: Session) -> dict:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    # ---- 用户（四个业务操作端 + 银行模拟端 + 管理员 + 预拨核销三角色 + 捐赠人C）----
    users = [
        User(username="donor_a", display_name="捐赠人方敏", role=models.ROLE_DONOR),
        User(username="donor_b", display_name="捐赠人陈澜", role=models.ROLE_DONOR),
        User(username="owner_li", display_name="项目负责人李主任", role=models.ROLE_OWNER),
        User(username="reviewer_zhao", display_name="审核人赵会计", role=models.ROLE_REVIEWER),
        User(username="finance_sun", display_name="财务孙出纳", role=models.ROLE_FINANCE),
        User(username="bank_op", display_name="虚构银行操作端", role=models.ROLE_BANK),
        User(username="admin", display_name="平台管理员", role=models.ROLE_ADMIN),
        User(username="supervisor_wang", display_name="主管王督导", role=models.ROLE_SUPERVISOR),
        User(username="partner_sun", display_name="合作机构阳光社工", role=models.ROLE_PARTNER),
        User(username="verifier_wu", display_name="核销员吴审查", role=models.ROLE_VERIFIER),
        User(username="donor_c", display_name="捐赠人林涛", role=models.ROLE_DONOR),
    ]
    db.add_all(users)
    db.flush()
    donor_a, donor_b = users[0], users[1]
    supervisor, partner = users[7], users[8]
    donor_c = users[10]

    project = Project(id=1, name="山区儿童午餐与通学公益项目（虚构演练）")
    db.add(project)
    project2 = Project(id=2, name="社区文化节公益活动（合作机构执行·虚构演练）")
    db.add(project2)
    db.flush()

    # ---- 承诺 + 到账 + 基金 ----
    def add_fund(donor: User, amount: int, purposes: list[str], ref: str,
                 proj: Project = project,
                 valid_from=SEED_DATE, valid_to=SEED_END) -> Fund:
        commitment = Commitment(
            donor_id=donor.id, project_id=proj.id,
            amount_cents=amount, currency="CNY",
            valid_from=valid_from, valid_to=valid_to,
            note=f"{donor.display_name}定向捐赠承诺",
        )
        commitment.purpose_codes = purposes
        db.add(commitment)
        db.flush()
        notice = ArrivalNotice(
            commitment_id=commitment.id, donor_id=donor.id,
            external_ref=ref, notified_amount_cents=amount,
            notified_currency="CNY", status="verified",
            arrived_at=dt.date(2026, 1, 10),
            verified_at=dt.datetime(2026, 1, 10, 10, 0, 0),
        )
        db.add(notice)
        db.flush()
        fund = Fund(
            donor_id=donor.id, commitment_id=commitment.id,
            arrival_notice_id=notice.id, project_id=proj.id,
            currency="CNY", valid_from=valid_from, valid_to=valid_to,
            original_amount_cents=amount, usable_cents=amount,
        )
        fund.purpose_codes = purposes
        db.add(fund)
        db.flush()
        return fund

    # 题目示例基线：A、B 各 80 元且都允许餐食（单位：分）
    fund_a = add_fund(donor_a, 8000, ["meal"], "ARR-A-001")
    fund_b = add_fund(donor_b, 8000, ["meal"], "ARR-B-001")
    # 合作机构样例：合格基金共 180 元（仅场地用途，覆盖活动期）
    fund_c = add_fund(donor_c, SAMPLE_APPROVED_TOTAL, ["venue"], "ARR-C-001", proj=project2)

    # ---- 合作机构预拨协议（定额补足法）+ 三个未来支付计划 ----
    agreement = PartnerAgreement(
        project_id=project2.id, partner_id=partner.id, supervisor_id=supervisor.id,
        purpose_code="venue",
        approved_total_cents=SAMPLE_APPROVED_TOTAL,
        unverified_limit_cents=SAMPLE_UNVERIFIED_LIMIT,
        activity_start=SAMPLE_ACTIVITY_START, activity_end=SAMPLE_ACTIVITY_END,
        replenishment="float",
    )
    db.add(agreement)
    db.flush()
    plans = [
        PartnerPlan(agreement_id=agreement.id, purpose_code="venue",
                    planned_date=dt.date(2026, 3, 2),
                    amount_cents=SAMPLE_PLAN_AMOUNT, note="场地费第一批（第1日）"),
        PartnerPlan(agreement_id=agreement.id, purpose_code="venue",
                    planned_date=dt.date(2026, 3, 4),
                    amount_cents=SAMPLE_PLAN_AMOUNT, note="场地费第二批（第3日）"),
        PartnerPlan(agreement_id=agreement.id, purpose_code="venue",
                    planned_date=dt.date(2026, 3, 6),
                    amount_cents=SAMPLE_PLAN_AMOUNT, note="场地费第三批（第5日）"),
    ]
    db.add_all(plans)

    db.commit()
    return {
        "project_id": project.id,
        "partner_project_id": project2.id,
        "agreement_id": agreement.id,
        "users": [{"id": u.id, "username": u.username,
                   "display_name": u.display_name, "role": u.role} for u in users],
        "funds": [{"id": fund_a.id, "donor": donor_a.display_name},
                  {"id": fund_b.id, "donor": donor_b.display_name},
                  {"id": fund_c.id, "donor": donor_c.display_name}],
    }


def ensure_seeded(db: Session) -> None:
    if db.scalar(select(User).limit(1)) is None:
        reset_database(db)

"""ORM 模型。

金额约定：全部以整数分（cent）存储，应用层禁止浮点金额。
基金守恒（每只基金任意时刻）：
    original_amount = usable + frozen + reserved + paid
其中 refunded_cents 是累计流量（已退回复原的金额），不参与上式余额恒等。
"""
from __future__ import annotations

import datetime as dt
import json
from sqlalchemy import (
    Boolean, Date, DateTime, ForeignKey, Integer, String, Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from .database import Base

# 角色
ROLE_DONOR = "donor"            # 捐赠人
ROLE_OWNER = "project_owner"    # 项目负责人（申请人）
ROLE_REVIEWER = "reviewer"      # 支出审核人
ROLE_FINANCE = "finance"        # 财务操作人
ROLE_BANK = "bank_operator"     # 虚构银行操作端
ROLE_ADMIN = "admin"
ROLE_SUPERVISOR = "supervisor"  # 主管：批准伙伴、用途、支付计划与未核销上限
ROLE_PARTNER = "partner"        # 合作机构：登记真实支出与凭证
ROLE_VERIFIER = "verifier"      # 核销员：逐项核用途、期间、金额与凭证身份

# 用途代码（虚构项目约定）
PURPOSES = {
    "meal": "餐食",
    "transport": "交通",
    "medicine": "药品",
    "tuition": "学费",
    "venue": "场地",
}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(32))


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    # active / terminating / terminated
    status: Mapped[str] = mapped_column(String(32), default="active")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())


class Commitment(Base):
    """捐赠承诺：捐方声明项目、允许用途、有效支出日期与币种金额。承诺本身不形成余额。"""
    __tablename__ = "commitments"
    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    purpose_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    valid_from: Mapped[dt.date] = mapped_column(Date)
    valid_to: Mapped[dt.date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    donor = relationship("User")
    project = relationship("Project")

    @property
    def purpose_codes(self) -> list[str]:
        return json.loads(self.purpose_codes_json)

    @purpose_codes.setter
    def purpose_codes(self, values: list[str]) -> None:
        self.purpose_codes_json = json.dumps(values, ensure_ascii=False)


class ArrivalNotice(Base):
    """实际到账通知。金额币种核实通过后才形成基金余额；外部流水号唯一，重复通知只计一笔。"""
    __tablename__ = "arrival_notices"
    id: Mapped[int] = mapped_column(primary_key=True)
    commitment_id: Mapped[int] = mapped_column(ForeignKey("commitments.id"))
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    external_ref: Mapped[str] = mapped_column(String(64), unique=True)
    notified_amount_cents: Mapped[int] = mapped_column(Integer)
    notified_currency: Mapped[str] = mapped_column(String(8))
    # pending / verified / rejected
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    duplicated: Mapped[bool] = mapped_column(Boolean, default=False)
    arrived_at: Mapped[dt.date] = mapped_column(Date)
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    commitment = relationship("Commitment")


class Fund(Base):
    """经核实到账形成的限定用途基金。一只基金对应一笔已核实到账及其捐方条件。"""
    __tablename__ = "funds"
    id: Mapped[int] = mapped_column(primary_key=True)
    donor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    commitment_id: Mapped[int] = mapped_column(ForeignKey("commitments.id"))
    arrival_notice_id: Mapped[int] = mapped_column(ForeignKey("arrival_notices.id"), unique=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    purpose_codes_json: Mapped[str] = mapped_column(Text, default="[]")
    valid_from: Mapped[dt.date] = mapped_column(Date)
    valid_to: Mapped[dt.date] = mapped_column(Date)

    original_amount_cents: Mapped[int] = mapped_column(Integer)
    usable_cents: Mapped[int] = mapped_column(Integer, default=0)      # 核可用
    frozen_cents: Mapped[int] = mapped_column(Integer, default=0)      # 捐方改意冻结（未用余额转人工协商）
    reserved_cents: Mapped[int] = mapped_column(Integer, default=0)    # 已占：处理中/未知付款
    paid_cents: Mapped[int] = mapped_column(Integer, default=0)        # 已付：成功付款净额（退回已复原）
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0)    # 已退：累计退回流量

    frozen_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    donor = relationship("User")
    project = relationship("Project")

    @property
    def purpose_codes(self) -> list[str]:
        return json.loads(self.purpose_codes_json)

    @purpose_codes.setter
    def purpose_codes(self, values: list[str]) -> None:
        self.purpose_codes_json = json.dumps(values, ensure_ascii=False)


class Expense(Base):
    """项目负责人提交的费用支出申请。"""
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    applicant_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    purpose_code: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    service_date: Mapped[dt.date] = mapped_column(Date)
    payee: Mapped[str] = mapped_column(String(128))   # 收款主体
    amount_cents: Mapped[int] = mapped_column(Integer)
    approved_amount_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    # submitted / approved / rejected / paid / partially_paid / closed
    status: Mapped[str] = mapped_column(String(32), default="submitted")
    review_note: Mapped[str] = mapped_column(Text, default="")
    public: Mapped[bool] = mapped_column(Boolean, default=False)  # 获准公开用途（捐方可见）
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    project = relationship("Project")
    applicant = relationship("User", foreign_keys=[applicant_id])
    reviewer = relationship("User", foreign_keys=[reviewer_id])


class Payment(Base):
    """财务付款单。未知期间继续占用原份额，只能凭原付款号查询，不得重发。

    kind = expense（项目方费用付款）/ advance（合作机构预拨付款）。
    预拨付款是基金的真实转出，expense_id 为空，经 Advance 关联预拨协议。
    """
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_no: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="expense")  # expense / advance
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"), nullable=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8))
    payee: Mapped[str] = mapped_column(String(128))
    # processing / unknown / success / failed
    status: Mapped[str] = mapped_column(String(16), default="processing")
    fail_reason: Mapped[str] = mapped_column(Text, default="")
    poll_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    expense = relationship("Expense")


class FundShare(Base):
    """承接协议行：一笔付款由若干基金份额合付，每份额独立满足全部用途条件。

    状态：reserved（已锁份额）/ paid（已付）/ released（付款失败已释放）/
          退回通过 refunded_cents 累计表达，paid 份额部分或全部退回后复原为可用。
    预拨付款的份额 expense_id 为空，经 payment_id 关联。
    """
    __tablename__ = "fund_shares"
    id: Mapped[int] = mapped_column(primary_key=True)
    expense_id: Mapped[int | None] = mapped_column(ForeignKey("expenses.id"), nullable=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    fund_id: Mapped[int] = mapped_column(ForeignKey("funds.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0)
    # reserved / paid / released
    status: Mapped[str] = mapped_column(String(16), default="reserved")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    fund = relationship("Fund")
    payment = relationship("Payment")


class Refund(Base):
    """真实退回：按原付款归属逐份申请恢复，每份累计退回不超过原份额。"""
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text, default="")
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    payment = relationship("Payment")


# ---------------------------------------------------------------- 合作机构预拨与核销
class PartnerAgreement(Base):
    """合作机构预拨协议：主管批准伙伴、活动用途、未来支付计划与未核销预拨上限。

    补足方式（本平台选定）：定额补足法 —— 每次核销后把伙伴手持未核销预拨补到
    批准的定额上限（受剩余已批准总额约束），较少发款、合作方有提前缓冲。

    计数器（全部整数分，原子条件更新，是额度守卫的权威）：
      advanced_cents  已成功拨出累计（预拨付款成功才计入，失败不计）
      inflight_cents  在途指令（processing/unknown 的预拨付款，同一时刻仅允许一笔）
      verified_cents  已核销累计（只解释钱的用途，不再扣基金）
      returned_cents  合作方已退回累计（真实到账才确认）
    不变式：advanced - verified - returned ∈ [0, unverified_limit]
            advanced - returned ≤ approved_total
    """
    __tablename__ = "partner_agreements"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    partner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    supervisor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    purpose_code: Mapped[str] = mapped_column(String(32))
    approved_total_cents: Mapped[int] = mapped_column(Integer)      # 已批准总额
    unverified_limit_cents: Mapped[int] = mapped_column(Integer)    # 未核销预拨上限
    activity_start: Mapped[dt.date] = mapped_column(Date)           # 活动用途期间
    activity_end: Mapped[dt.date] = mapped_column(Date)
    replenishment: Mapped[str] = mapped_column(String(16), default="float")  # float=定额补足
    # active / terminating（停止新预拨，待核清）/ closed（合作终止结清）
    status: Mapped[str] = mapped_column(String(16), default="active")
    advanced_cents: Mapped[int] = mapped_column(Integer, default=0)
    inflight_cents: Mapped[int] = mapped_column(Integer, default=0)
    verified_cents: Mapped[int] = mapped_column(Integer, default=0)
    returned_cents: Mapped[int] = mapped_column(Integer, default=0)
    terminate_responsible: Mapped[str] = mapped_column(String(64), default="")  # 未核销责任人
    terminate_deadline: Mapped[str] = mapped_column(String(128), default="")    # 截止说明
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    project = relationship("Project")
    partner = relationship("User", foreign_keys=[partner_id])
    supervisor = relationship("User", foreign_keys=[supervisor_id])


class PartnerPlan(Base):
    """未来支付计划：主管批准的计划支付日期、用途与金额，是核销员核对的基准。"""
    __tablename__ = "partner_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("partner_agreements.id"))
    purpose_code: Mapped[str] = mapped_column(String(32))
    planned_date: Mapped[dt.date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    # approved / cancelled（计划取消；若钱已拨，预拨余额仍在合作方处须核清）
    status: Mapped[str] = mapped_column(String(16), default="approved")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    agreement = relationship("PartnerAgreement")


class Advance(Base):
    """预拨指令：一次基金 → 合作机构的真实转出（对应一笔 kind=advance 的付款）。"""
    __tablename__ = "advances"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("partner_agreements.id"))
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), unique=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    agreement = relationship("PartnerAgreement")
    payment = relationship("Payment")


class PartnerExpense(Base):
    """合作方登记的真实支出（用预拨金支付给供应商），逐笔等待核销。

    状态机：reported（实支待核）→ verified（已核销）
                                 → returned（核销员退回，撤核销资格，钱仍在供应商处）
            returned → reported（补证后重新待核）/ replaced（换合格支出结清）
                     / settled（退回款项结清）
    """
    __tablename__ = "partner_expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("partner_agreements.id"))
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("partner_plans.id"), nullable=True)
    purpose_code: Mapped[str] = mapped_column(String(32))
    amount_cents: Mapped[int] = mapped_column(Integer)
    spent_date: Mapped[dt.date] = mapped_column(Date)
    payee: Mapped[str] = mapped_column(String(128))     # 实际收款供应商
    note: Mapped[str] = mapped_column(Text, default="")
    # reported / verified / returned / replaced / settled
    status: Mapped[str] = mapped_column(String(16), default="reported")
    review_note: Mapped[str] = mapped_column(Text, default="")
    verifier_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    replaces_id: Mapped[int | None] = mapped_column(ForeignKey("partner_expenses.id"),
                                                    nullable=True)  # 换合格支出：替代的被退回费用
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    agreement = relationship("PartnerAgreement")
    plan = relationship("PartnerPlan")


class Voucher(Base):
    """原始凭证：合作方持有，可按可用余额拆用到多笔费用；跨活动已核销部分不得重用。

    used_cents = 已被费用占用（applied）+ 已核销消耗（consumed）的合计；
    可用余额 = total_amount_cents - used_cents，原子条件更新防止双用。
    """
    __tablename__ = "vouchers"
    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_no: Mapped[str] = mapped_column(String(64), unique=True)  # 凭证身份号
    partner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    issuer: Mapped[str] = mapped_column(String(128))                  # 开票方/供应商
    total_amount_cents: Mapped[int] = mapped_column(Integer)
    used_cents: Mapped[int] = mapped_column(Integer, default=0)
    issued_date: Mapped[dt.date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    partner = relationship("User")


class VoucherApplication(Base):
    """凭证使用行：一张凭证可支持多笔费用，一笔费用可由多张凭证支持。

    applied（占用中，费用待核）/ consumed（费用已核销，永久消耗）/
    released（费用被退回，占用释放回凭证可用余额）。
    """
    __tablename__ = "voucher_applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("vouchers.id"))
    expense_id: Mapped[int] = mapped_column(ForeignKey("partner_expenses.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    # applied / consumed / released
    status: Mapped[str] = mapped_column(String(16), default="applied")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    voucher = relationship("Voucher")


class PartnerReturn(Base):
    """合作方退回款项：必须有真实银行到账，并追原预拨资金来源逐份还原基金。

    declared（合作方已声明，待财务凭流水号核到账）→ confirmed（已确认入账）
             → failed（银行端明确失败/查无此到账）。
    """
    __tablename__ = "partner_returns"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(ForeignKey("partner_agreements.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    external_ref: Mapped[str] = mapped_column(String(64), unique=True)  # 银行到账流水号
    # declared / confirmed / failed
    status: Mapped[str] = mapped_column(String(16), default="declared")
    fail_reason: Mapped[str] = mapped_column(Text, default="")
    settles_expense_id: Mapped[int | None] = mapped_column(
        ForeignKey("partner_expenses.id"), nullable=True)  # 退回款项结清的被退回费用
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    agreement = relationship("PartnerAgreement")


class SimBankRecord(Base):
    """虚构银行端记录：对每个付款号预置 success / failed / unknown 的演练结果。

    record_type = payment（我方付款）/ refund（合作方退回到账）。
    """
    __tablename__ = "sim_bank_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    ref_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    record_type: Mapped[str] = mapped_column(String(16), default="payment")  # payment / refund
    amount_cents: Mapped[int] = mapped_column(Integer)
    # 操作员声明的结果：success / failed / unknown
    declared_outcome: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now(),
                                                    onupdate=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    @property
    def detail(self) -> dict:
        return json.loads(self.detail_json)

    @detail.setter
    def detail(self, value: dict) -> None:
        self.detail_json = json.dumps(value, ensure_ascii=False)

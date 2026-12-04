"""Merchant analytics summary service powered by DynamoDB pre-aggregated DailyMetrics."""

from __future__ import annotations

from datetime import timedelta

from models.api import AnalyticsSummaryDto, DailySeriesPointDto
from models.common import ChargeStatus, utc_now
from repositories.dynamodb_repo import DynamoDBRepository
from services.charge_service import to_charge_dto


class AnalyticsService:
    def __init__(self, repo: DynamoDBRepository) -> None:
        self._repo = repo

    def get_summary(self, tenant_id: str, days: int = 14) -> AnalyticsSummaryDto:
        days = max(1, min(30, days))
        today = utc_now().date()
        start_30 = (today - timedelta(days=29)).isoformat()
        today_str = today.isoformat()
        week_start = (today - timedelta(days=6)).isoformat()

        raw_metrics = self._repo.get_daily_metrics(tenant_id, start_30, today_str)
        by_day = {str(row["SK"]).removeprefix("DAY#"): row for row in raw_metrics}

        today_cents = 0
        today_count = 0
        week_cents = 0
        week_count = 0
        month_cents = 0
        month_count = 0

        for day_str, row in by_day.items():
            cc = max(0, int(row.get("confirmed_count", 0)))
            cm = max(0, int(row.get("confirmed_cents", 0)))

            month_cents += cm
            month_count += cc

            if day_str >= week_start:
                week_cents += cm
                week_count += cc
            if day_str == today_str:
                today_cents = cm
                today_count = cc

        # Exact live 30-day counts from GSI3 so transitions (e.g. pending -> expired/confirmed) never double-count
        total_confirmed = self._repo.count_charges_by_status(
            tenant_id, ChargeStatus.CONFIRMED, start_30, today_str
        )
        total_pending = self._repo.count_charges_by_status(
            tenant_id, ChargeStatus.AWAITING_PAYMENT, start_30, today_str
        ) + self._repo.count_charges_by_status(
            tenant_id, ChargeStatus.CREATING, start_30, today_str
        )
        total_expired = self._repo.count_charges_by_status(
            tenant_id, ChargeStatus.EXPIRED, start_30, today_str
        )
        total_failed = (
            self._repo.count_charges_by_status(
                tenant_id, ChargeStatus.FAILED, start_30, today_str
            )
            + self._repo.count_charges_by_status(
                tenant_id, ChargeStatus.CANCELLED, start_30, today_str
            )
            + self._repo.count_charges_by_status(
                tenant_id, ChargeStatus.UNDER_REVIEW, start_30, today_str
            )
        )

        series: list[DailySeriesPointDto] = []
        for offset in range(days - 1, -1, -1):
            d_str = (today - timedelta(days=offset)).isoformat()
            row = by_day.get(d_str, {})
            series.append(
                DailySeriesPointDto(
                    date=d_str,
                    confirmedCount=max(0, int(row.get("confirmed_count", 0))),
                    confirmedCents=max(0, int(row.get("confirmed_cents", 0))),
                    pendingCount=max(0, int(row.get("pending_count", 0))),
                    failedCount=max(0, int(row.get("failed_count", 0))),
                    expiredCount=max(0, int(row.get("expired_count", 0))),
                )
            )

        recent_rows, _ = self._repo.list_charges(tenant_id=tenant_id, limit=10)
        recent_charges = [to_charge_dto(item, include_qr=False) for item in recent_rows]

        return AnalyticsSummaryDto(
            todayCents=today_cents,
            todayCount=today_count,
            weekCents=week_cents,
            weekCount=week_count,
            monthCents=month_cents,
            monthCount=month_count,
            totalConfirmedCount=total_confirmed,
            totalPendingCount=total_pending,
            totalFailedCount=total_failed,
            totalExpiredCount=total_expired,
            series=series,
            recentCharges=recent_charges,
        )

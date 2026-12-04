"""Merchant analytics summary service powered by DynamoDB pre-aggregated DailyMetrics."""

from __future__ import annotations

from datetime import timedelta

from models.api import AnalyticsSummaryDto, DailySeriesPointDto
from models.common import utc_now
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
        total_confirmed = 0
        total_pending = 0
        total_failed = 0
        total_expired = 0

        for day_str, row in by_day.items():
            cc = int(row.get("confirmed_count", 0))
            cm = int(row.get("confirmed_cents", 0))
            pc = int(row.get("pending_count", 0))
            fc = int(row.get("failed_count", 0))
            ec = int(row.get("expired_count", 0))

            month_cents += cm
            month_count += cc
            total_confirmed += cc
            total_pending += pc
            total_failed += fc
            total_expired += ec

            if day_str >= week_start:
                week_cents += cm
                week_count += cc
            if day_str == today_str:
                today_cents = cm
                today_count = cc

        series: list[DailySeriesPointDto] = []
        for offset in range(days - 1, -1, -1):
            d_str = (today - timedelta(days=offset)).isoformat()
            row = by_day.get(d_str, {})
            series.append(
                DailySeriesPointDto(
                    date=d_str,
                    confirmedCount=int(row.get("confirmed_count", 0)),
                    confirmedCents=int(row.get("confirmed_cents", 0)),
                    pendingCount=int(row.get("pending_count", 0)),
                    failedCount=int(row.get("failed_count", 0)),
                    expiredCount=int(row.get("expired_count", 0)),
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

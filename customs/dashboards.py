"""
Enhanced Django views for Customs Clearance Engine with dashboard and visualizations.
Add these views to your customs/views.py or create a new dashboards/views.py

Features:
- Dashboard with overview statistics
- Charts (donut, bar, line) using Chart.js
- Shipment status breakdown
- Risk analysis
- Payment analytics
- Performance metrics
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Sum, Avg, Q
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from customs.models import (
    Shipment, Declaration, Inspection, Payment, 
    DutyAssessment
)





@api_view(['GET'])
@permission_classes([IsAuthenticated])
def shipment_statistics(request):
    """
    API endpoint for shipment statistics.
    URL: /api/statistics/shipments/
    """
    today = timezone.now().date()
    last_30_days = today - timedelta(days=30)
    
    total = Shipment.objects.count()
    cleared = Shipment.objects.filter(status=Shipment.Status.CLEARED).count()
    today_count = Shipment.objects.filter(created_at__date=today).count()
    pending = Shipment.objects.filter(
        status__in=[
            Shipment.Status.FILED,
            Shipment.Status.UNDER_ASSESSMENT,
            Shipment.Status.INSPECTION_PENDING,
            Shipment.Status.DUTY_PENDING,
        ]
    ).count()
    
    clearance_rate = (cleared / total * 100) if total > 0 else 0
    
    status_breakdown = list(Shipment.objects.values('status').annotate(count=Count('id')))
    
    total_value = Declaration.objects.aggregate(
        total=Sum('declared_value_inr')
    )['total'] or Decimal('0')
    
    # 30-day timeline
    qs = Shipment.objects.filter(created_at__date__gte=last_30_days)\
        .annotate(day=TruncDate('created_at'))\
        .values('day').annotate(count=Count('id'))
    counts_by_date = {item['day']: item['count'] for item in qs if item['day']}
    daily = [
        {'date': (today - timedelta(days=i)).isoformat(), 'count': counts_by_date.get(today - timedelta(days=i), 0)}
        for i in range(29, -1, -1)
    ]
    
    return Response({
        'total': total,
        'total_shipments': total,
        'today': today_count,
        'cleared': cleared,
        'cleared_shipments': cleared,
        'pending': pending,
        'clearance_rate': round(clearance_rate, 1),
        'total_value': str(total_value),
        'by_status': status_breakdown,
        'status_breakdown': status_breakdown,
        'daily': daily,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def risk_analytics(request):
    """
    API endpoint for risk analytics.
    URL: /api/statistics/risk/
    """
    low_risk = Shipment.objects.filter(risk_score__lt=0.35).count()
    med_risk = Shipment.objects.filter(risk_score__gte=0.35, risk_score__lt=0.65).count()
    high_risk = Shipment.objects.filter(risk_score__gte=0.65).count()
    flagged_count = Shipment.objects.filter(fraud_flag=True).count()

    low_avg = Shipment.objects.filter(risk_score__lt=0.35).aggregate(avg=Avg('risk_score'))['avg'] or 0.15
    med_avg = Shipment.objects.filter(risk_score__gte=0.35, risk_score__lt=0.65).aggregate(avg=Avg('risk_score'))['avg'] or 0.50
    high_avg = Shipment.objects.filter(risk_score__gte=0.65).aggregate(avg=Avg('risk_score'))['avg'] or 0.85

    risk_data = [
        {'risk_category': 'LOW', 'count': low_risk, 'avg_score': round(float(low_avg), 3)},
        {'risk_category': 'MEDIUM', 'count': med_risk, 'avg_score': round(float(med_avg), 3)},
        {'risk_category': 'HIGH', 'count': high_risk, 'avg_score': round(float(high_avg), 3)},
    ]
    
    return Response({
        'low': low_risk,
        'medium': med_risk,
        'high': high_risk,
        'flagged': flagged_count,
        'risk_distribution': list(risk_data),
        'high_risk_shipments': high_risk,
        'average_risk_score': float(
            Shipment.objects.aggregate(
                avg=Avg('risk_score')
            )['avg'] or 0
        ),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def payment_analytics(request):
    """
    API endpoint for payment analytics.
    URL: /api/statistics/payments/
    """
    payment_data = Payment.objects.values('status').annotate(
        total=Sum('amount_inr'),
        count=Count('id')
    )
    
    total_payments = Payment.objects.aggregate(
        total=Sum('amount_inr')
    )['total'] or Decimal('0')

    total_collected = Payment.objects.filter(
        status=Payment.PaymentStatus.COMPLETED
    ).aggregate(
        total=Sum('amount_inr')
    )['total'] or Decimal('0')
    
    return Response({
        'payment_breakdown': [
            {
                'status': p['status'],
                'total': str(p['total'] or 0),
                'count': p['count']
            }
            for p in payment_data
        ],
        'total_amount': str(total_payments),
        'total_collected': str(total_collected),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def inspection_analytics(request):
    """
    API endpoint for inspection analytics.
    URL: /api/statistics/inspections/
    """
    inspection_data = Inspection.objects.values('result').annotate(
        count=Count('id')
    )
    
    total_inspections = Inspection.objects.count()
    passed = Inspection.objects.filter(result=Inspection.Result.PASS_).count()
    
    return Response({
        'result_breakdown': list(inspection_data),
        'total_inspections': total_inspections,
        'pass_rate': (passed / total_inspections * 100) if total_inspections > 0 else 0,
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def performance_metrics(request):
    """
    API endpoint for performance metrics.
    URL: /api/statistics/performance/
    """
    today = timezone.now().date()
    last_7_days = today - timedelta(days=7)
    last_30_days = today - timedelta(days=30)
    
    # Weekly metrics
    weekly_shipments = Shipment.objects.filter(
        created_at__date__gte=last_7_days
    ).count()
    
    weekly_cleared = Shipment.objects.filter(
        Q(cleared_at__date__gte=last_7_days) | Q(created_at__date__gte=last_7_days, status=Shipment.Status.CLEARED),
        status=Shipment.Status.CLEARED
    ).count()
    
    # Monthly metrics
    monthly_shipments = Shipment.objects.filter(
        created_at__date__gte=last_30_days
    ).count()
    
    monthly_duty = DutyAssessment.objects.filter(
        declaration__shipment__created_at__date__gte=last_30_days
    ).aggregate(total=Sum('duty_amount_inr'))['total'] or Decimal('0')

    avg_days = Shipment.objects.filter(
        predicted_clearance_days__isnull=False
    ).aggregate(avg=Avg('predicted_clearance_days'))['avg'] or 3.2
    
    return Response({
        'avg_days': round(float(avg_days), 1),
        'weekly': {
            'shipments': weekly_shipments,
            'cleared': weekly_cleared,
            'clearance_rate': (weekly_cleared / weekly_shipments * 100) if weekly_shipments > 0 else 0,
        },
        'monthly': {
            'shipments': monthly_shipments,
            'total_duty': str(monthly_duty),
        },
    })

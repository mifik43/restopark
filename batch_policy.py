"""Calendar and physical batch eligibility, independent of financial reporting."""
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from flask import current_app


def business_date(at=None):
    if at is None: at=datetime.now(timezone.utc)
    if at.tzinfo is None: at=at.replace(tzinfo=timezone.utc)
    return at.astimezone(ZoneInfo(current_app.config['RESTAURANT_TIMEZONE'])).date()


def usable(layer, today, expiry_required=False):
    # A printed use-by date remains valid through that local calendar day.
    return (layer.expires_on is not None and layer.expires_on>=today
            or layer.expires_on is None and not expiry_required)


def expiry_state(layer,today,days):
    if layer.expires_on is None:return 'unknown'
    if layer.expires_on<today:return 'expired'
    if layer.expires_on<=today+timedelta(days=days):return 'soon'
    return 'fresh'


def fefo_key(layer):
    # Dated batches go in earliest-expiry order; undated legacy stock retains FIFO.
    return (layer.expires_on is None,layer.expires_on,layer.id)

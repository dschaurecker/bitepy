"""Definitions for the two supported, homogeneous delivery-product grids."""

import pandas as pd

PRODUCT_TYPES = {
    "1h": (60, ("Intraday_Hour_Power", "XBID_Hour_Power")),
    "15min": (15, ("Intraday_Quarter_Hour_Power", "XBID_Quarter_Hour_Power")),
}


def product_definition(product_type):
    if product_type not in PRODUCT_TYPES:
        raise ValueError("product_type must be '1h' or '15min'")
    return PRODUCT_TYPES[product_type]


def validate_data_product_type(df, product_type):
    """Validate the duration of each order, including on the shared hourly grid."""
    minutes, _ = product_definition(product_type)
    column = "product_duration_minutes"
    if column not in df:
        if product_type == "15min":
            raise ValueError(
                "15min order data must include product_duration_minutes=15; "
                "reparse the raw EPEX data with Data(product_type='15min')"
            )
        return
    if not df[column].eq(minutes).fillna(False).all():
        raise ValueError(f"Data product duration does not match product_type={product_type!r}")


def validate_delivery_grid(times, product_type):
    """Require delivery times to align to the selected grid in UTC."""
    minutes, _ = product_definition(product_type)
    timestamps = pd.to_datetime(times, utc=True)
    interval = f"{minutes}min"
    if isinstance(timestamps, pd.Series):
        aligned = timestamps.eq(timestamps.dt.floor(interval))
    else:
        aligned = timestamps == timestamps.floor(interval)
    if not aligned.all():
        raise ValueError(f"delivery times must align to the {product_type} product grid")

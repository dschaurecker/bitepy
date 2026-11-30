"""Optional Polars reader for the post-2020 EPEX order format."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from io import BytesIO
import multiprocessing
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import polars as pl


_RENAME = {
    "OrderId": "order", "InitialId": "initial", "DeliveryStart": "start",
    "Side": "side", "Price": "price", "ValidityTime": "validity",
    "ActionCode": "action", "TransactionTime": "transaction", "Quantity": "quantity",
}
_DEDUP_COLS = ["OrderId", "InitialId", "ActionCode", "ValidityTime", "Price", "Quantity"]


def _read_raw_epex_file_fast(
    day: date, datapath: str, product_names: tuple[str, ...], minutes: int
) -> pl.DataFrame:
    folder = Path(datapath) / f"{day:%Y}" / f"{day:%m}"
    filename = next(iter(sorted(folder.glob(f"*Continuous_Orders-DE-{day:%Y%m%d}*.zip"))), None)
    if filename is None:
        raise FileNotFoundError(f"No EPEX order archive for {day} in {folder}")
    with ZipFile(filename) as archive:
        raw = archive.read(filename.stem)
    df = (
        pl.read_csv(BytesIO(raw), skip_rows=1, infer_schema_length=10_000)
        .filter(
            (pl.col("UserDefinedBlock") == "N")
            & pl.col("Product").is_in(product_names)
            & pl.col("ActionCode").is_in(["A", "D", "C", "I"])
        )
        .unique(subset=_DEDUP_COLS, keep="first", maintain_order=True)
        .with_columns(
            pl.col("DeliveryStart", "DeliveryEnd").str.strptime(
                pl.Datetime("ms"), "%Y-%m-%dT%H:%M:%SZ"
            ),
        )
    )

    period_ms = minutes * 60_000
    starts = pl.col("DeliveryStart").dt.epoch("ms")
    ends = pl.col("DeliveryEnd").dt.epoch("ms")
    if df.select(((ends - starts) != period_ms).fill_null(True).any()).item():
        raise ValueError(f"{filename}: delivery duration differs from {minutes} minutes")
    if df.select((starts % period_ms != 0).fill_null(True).any()).item():
        raise ValueError(f"{filename}: delivery starts must align to the {minutes}-minute product grid")
    if "QuantityUnit" in df and not df["QuantityUnit"].is_in(["MW", "MAW"]).fill_null(False).all():
        raise ValueError(f"{filename}: EPEX Quantity must use MW")
    if "VolumeUnit" in df and not df["VolumeUnit"].eq("MWH").fill_null(False).all():
        raise ValueError(f"{filename}: EPEX Volume must use MWh")
    if "Volume" in df:
        energy = pl.col("Quantity") * minutes / 60
        if df.select(((pl.col("Volume") - energy).abs() > 1e-9).fill_null(True).any()).item():
            raise ValueError(f"{filename}: Volume must equal Quantity times product duration")

    df = df.select(list(_RENAME)).rename(_RENAME).with_columns(
        pl.col("validity", "transaction").str.strptime(
            pl.Datetime("ms"), "%Y-%m-%dT%H:%M:%S%.fZ"
        ),
        pl.col("initial").cast(pl.Int64),
        pl.col("price", "quantity").cast(pl.Float64),
    )

    # Remove iceberg orders
    iceberg_ids = df.filter(pl.col("action") == "I")["initial"].unique().to_list()
    df = df.filter(~pl.col("initial").is_in(iceberg_ids))

    df = df.with_row_index("_idx")

    # Process change messages (shift instead of while loop)
    c_orders = df.filter(pl.col("action") == "C")["order"].unique().to_list()
    a_orders = df.filter(pl.col("action") == "A")["order"].unique().to_list()
    orders_to_process = list(set(c_orders) & set(a_orders))

    if orders_to_process:
        chain = (
            df.filter(
                pl.col("order").is_in(orders_to_process)
                & pl.col("action").is_in(["A", "C"])
            )
            .sort("transaction", "_idx")
        )

        chain = chain.with_columns(
            pl.col("transaction").shift(-1).over("order").alias("_new_validity")
        )

        updates = chain.filter(pl.col("_new_validity").is_not_null())
        update_map = dict(zip(updates["_idx"].to_list(), updates["_new_validity"].to_list()))

        if update_map:
            update_indices = list(update_map.keys())
            df = df.with_columns(
                pl.when(pl.col("_idx").is_in(update_indices))
                .then(
                    pl.col("_idx").replace_strict(
                        update_map, default=None, return_dtype=pl.Datetime("ms")
                    )
                )
                .otherwise(pl.col("validity"))
                .alias("validity")
            )

        c_indices = df.filter(
            pl.col("order").is_in(orders_to_process) & (pl.col("action") == "C")
        )["_idx"].to_list()
        df = df.with_columns(
            pl.when(pl.col("_idx").is_in(c_indices))
            .then(pl.lit("A"))
            .otherwise(pl.col("action"))
            .alias("action")
        )

    # Process cancel messages
    cancel_messages = df.filter(pl.col("action") == "D")
    a_orders_for_cancel = df.filter(pl.col("action") == "A")["order"].unique().to_list()
    cancel_messages = cancel_messages.filter(pl.col("order").is_in(a_orders_for_cancel))

    if not cancel_messages.is_empty():
        a_rows = (
            df.filter(
                (pl.col("action") == "A") & pl.col("order").is_in(cancel_messages["order"].to_list())
            )
            .sort("transaction", "_idx")
            .unique(subset=["order"], keep="last", maintain_order=True)
            .select("order", "_idx")
            .rename({"_idx": "_a_idx"})
        )

        merged = cancel_messages.select("order", "transaction", "_idx").join(a_rows, on="order")

        update_map = dict(zip(merged["_a_idx"].to_list(), merged["transaction"].to_list()))
        if update_map:
            df = df.with_columns(
                pl.when(pl.col("_idx").is_in(list(update_map.keys())))
                .then(
                    pl.col("_idx").replace_strict(
                        update_map, default=None, return_dtype=pl.Datetime("ms")
                    )
                )
                .otherwise(pl.col("validity"))
                .alias("validity")
            )

    df = df.filter(pl.col("action") != "D").drop("order", "action", "_idx")

    df = df.with_columns(
        pl.col("start").dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        pl.col("transaction").dt.strftime("%Y-%m-%dT%H:%M:%S.%3fZ"),
        pl.col("validity").dt.strftime("%Y-%m-%dT%H:%M:%S.%3fZ"),
    )

    return df


def _save_day(day: date, frames: dict[date, pl.DataFrame], savepath: Path, minutes: int):
    following = day + timedelta(days=1)
    frame = pl.concat([frames[day], frames[following]]) if following in frames else frames[day]
    daily = (
        frame.filter(pl.col("transaction").str.slice(0, 10) == day.isoformat())
        .sort("transaction", maintain_order=True)
        .with_row_index("id")
        .with_columns(
            pl.col("price").round(2),
            pl.col("quantity").round(1),
            pl.lit(minutes).alias("product_duration_minutes"),
        )
        .select("id", "initial", "side", "start", "transaction", "validity", "price", "quantity",
                "product_duration_minutes")
    )
    csv_name = f"orderbook_{day}.csv"
    with ZipFile(savepath / f"{csv_name}.zip", "w", ZIP_DEFLATED) as archive:
        with archive.open(csv_name, "w") as output:
            daily.write_csv(output)


def _process_chunk(start, end, raw_end, datapath, savepath, product_names, minutes, max_workers):
    last_raw = min(end + timedelta(days=1), raw_end)
    days = [start + timedelta(days=offset) for offset in range((last_raw - start).days + 1)]
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            day: executor.submit(_read_raw_epex_file_fast, day, datapath, product_names, minutes)
            for day in days
        }
        frames = {day: future.result() for day, future in futures.items()}
    for day in days[: (end - start).days + 1]:
        _save_day(day, frames, savepath, minutes)


def parse_epex_fast(start, end, datapath, savepath, product_names, minutes, max_workers, chunk_size, verbose):
    if max_workers < 1 or chunk_size < 1:
        raise ValueError("max_workers and chunk_size must be positive")
    if start > end or start.year < 2021:
        raise ValueError("Fast EPEX parsing requires an ordered date range in 2021 or later")
    savepath = Path(savepath)
    savepath.mkdir(parents=True, exist_ok=True)

    # Polars runs threads internally. A fresh process avoids inheriting them
    # and releases each chunk's memory when it exits.
    context = multiprocessing.get_context("spawn")
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=chunk_size - 1), end)
        if verbose:
            print(f"Parsing EPEX orders for {chunk_start} to {chunk_end}", flush=True)
        child = context.Process(
            target=_process_chunk,
            args=(chunk_start, chunk_end, end, datapath, savepath, product_names, minutes, max_workers),
        )
        child.start()
        child.join()
        exit_code = child.exitcode
        child.close()
        if exit_code != 0:
            raise RuntimeError(f"EPEX parsing failed for {chunk_start} to {chunk_end} (exit code {exit_code})")
        chunk_start = chunk_end + timedelta(days=1)

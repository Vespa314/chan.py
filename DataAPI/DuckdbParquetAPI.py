"""从 ashare_data_lake 的 parquet 读取 K 线。

日线仍是一年一个文件。分钟线是 ``year=YYYY/month=MM.parquet``。

每次查询打开一个内存 DuckDB，直接 ``read_parquet``，不打开 ``catalog.duckdb``。
湖根目录默认 ``/home/tedzenghk/ashare_data_lake``，可用环境变量 ``ASHARE_DATA_LAKE`` 覆盖。
"""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from typing import Iterator, Optional

import duckdb

from Common.CEnum import AUTYPE, DATA_FIELD, KL_TYPE
from Common.ChanException import CChanException, ErrCode
from Common.CTime import CTime
from Common.func_util import kltype_lt_day, str2float
from KLine.KLine_Unit import CKLine_Unit

from .CommonStockAPI import CCommonStockApi

_DEFAULT_LAKE = "/home/tedzenghk/ashare_data_lake"
_MINUTE_FREQ = {
    KL_TYPE.K_1M: "1m",
    KL_TYPE.K_5M: "5m",
    KL_TYPE.K_15M: "15m",
    KL_TYPE.K_30M: "30m",
    KL_TYPE.K_60M: "60m",
}
_QA_EXCHANGE_SUFFIX = (".XSHG", ".XSHE", ".XBEI", ".INDX", ".RI")
_ALIAS_SUFFIX_MAP = {".SH": ".XSHG", ".SZ": ".XSHE", ".BJ": ".XBEI"}


def lake_root() -> Path:
    return Path(os.environ.get("ASHARE_DATA_LAKE", _DEFAULT_LAKE))


def _normalize_code_text(code: str) -> str:
    return str(code).strip().upper()


def _split_symbol_exchange(code: str) -> tuple[str, Optional[str]]:
    text = _normalize_code_text(code)
    for alias, canonical in _ALIAS_SUFFIX_MAP.items():
        if text.endswith(alias):
            text = text.removesuffix(alias) + canonical
            break
    if text.endswith(_QA_EXCHANGE_SUFFIX):
        symbol, exchange = text.rsplit(".", 1)
        return symbol, f".{exchange}"
    return text, None


def detect_is_index(code: str) -> bool:
    """与 QAClickhouse 数据源同一套指数判断。"""
    symbol, exchange = _split_symbol_exchange(code)
    digits = "".join(ch for ch in symbol if ch.isdigit())
    num = digits[:6] if len(digits) >= 6 else symbol
    if exchange in (".INDX", ".RI"):
        return True
    if exchange == ".XSHG":
        return num.startswith(("000", "880", "881"))
    if exchange == ".XSHE":
        return num.startswith("399")
    if exchange == ".XBEI":
        return False
    if len(num) >= 6:
        return num.startswith(("000", "399", "880", "881"))
    return False


def _stock_format(code: str) -> str:
    normalized = _normalize_code_text(code)
    if normalized.endswith((".XSHG", ".XSHE", ".XBEI")):
        return normalized
    for source_suffix, target_suffix in _ALIAS_SUFFIX_MAP.items():
        if normalized.endswith(source_suffix):
            return normalized.removesuffix(source_suffix) + target_suffix
    if normalized[:2] in {"43", "83", "87", "92"}:
        return normalized + ".XBEI"
    if normalized[0] in {"5", "6", "9"} or normalized[:3] in {
        "009", "110", "126", "201", "202", "203", "204",
    }:
        return normalized + ".XSHG"
    return normalized + ".XSHE"


def _index_format(code: str) -> str:
    normalized = _normalize_code_text(code)
    if normalized.endswith(_QA_EXCHANGE_SUFFIX):
        return normalized
    if normalized.startswith("399") or normalized.startswith(("15", "16", "18")):
        return normalized + ".XSHE"
    return normalized + ".XSHG"


def to_order_book_id(code: str, *, is_index: bool) -> str:
    symbol, exchange = _split_symbol_exchange(code)
    if exchange is not None:
        return f"{symbol}{exchange}"
    return _index_format(symbol) if is_index else _stock_format(symbol)


def _parse_bound(text: Optional[str], *, default: str, intraday: bool, is_end: bool) -> tuple[str, date]:
    raw = str(text).strip() if text else default
    day = date.fromisoformat(raw[:10])
    if not intraday:
        return day.isoformat(), day
    if len(raw) >= 19:
        return raw[:19], day
    clock = "15:30:00" if is_end else "09:00:00"
    return f"{day.isoformat()} {clock}", day


def _year_files(directory: Path, first: int, last: int) -> list[Path]:
    return [
        path
        for year in range(first, last + 1)
        if (path := directory / f"year={year}.parquet").is_file()
    ]


def _month_files(directory: Path, begin_day: date, end_day: date) -> list[Path]:
    """Minute bars live in ``year=YYYY/month=MM.parquet``. Keep a leftover year file too."""
    files: list[Path] = []
    year, month = begin_day.year, begin_day.month
    while (year, month) <= (end_day.year, end_day.month):
        path = directory / f"year={year}" / f"month={month:02d}.parquet"
        if path.is_file():
            files.append(path)
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    files.extend(_year_files(directory, begin_day.year, end_day.year))
    return files


def _quote_paths(paths: list[Path]) -> str:
    inner = ", ".join("'" + str(path).replace("'", "''") + "'" for path in paths)
    return f"[{inner}]"


def source_files(
    order_book_id: str,
    k_type: KL_TYPE,
    begin_date: Optional[str],
    end_date: Optional[str],
    *,
    is_index: bool,
) -> list[Path]:
    """本次查询会打开的 parquet。日更替换这些文件后，mtime 会变。"""
    intraday = k_type != KL_TYPE.K_DAY
    _, begin_day = _parse_bound(begin_date, default="1990-01-01", intraday=intraday, is_end=False)
    _, end_day = _parse_bound(end_date, default=date.today().isoformat(), intraday=intraday, is_end=True)
    root = lake_root()
    freq = _MINUTE_FREQ.get(k_type)
    if k_type == KL_TYPE.K_DAY:
        price_dir = root / ("index_daily_bars" if is_index else "daily_bars")
        files = _year_files(price_dir, begin_day.year, end_day.year)
    elif freq is not None:
        price_dir = root / ("index_minute_bars" if is_index else "minute_bars") / freq
        files = _month_files(price_dir, begin_day, end_day)
    else:
        return []
    if not is_index and intraday:
        files.extend(_year_files(root / "daily_bars", begin_day.year - 1, end_day.year))
    return files


def parquet_revision(
    code: str,
    k_type: KL_TYPE,
    begin_date: Optional[str],
    end_date: Optional[str],
) -> float:
    """所用 parquet 的最大 mtime。文件被原子替换后，下一次读取应重新计算。"""
    is_index = detect_is_index(code)
    order_book_id = to_order_book_id(code, is_index=is_index)
    files = source_files(order_book_id, k_type, begin_date, end_date, is_index=is_index)
    if not files:
        return 0.0
    return max(path.stat().st_mtime for path in files)


class CDuckdbParquet(CCommonStockApi):
    """从数据湖 parquet 读取个股或指数 K 线。"""

    def __init__(
        self,
        code: str,
        k_type: KL_TYPE = KL_TYPE.K_DAY,
        begin_date: Optional[str] = None,
        end_date: Optional[str] = None,
        autype: AUTYPE = AUTYPE.QFQ,
    ) -> None:
        self.is_index = detect_is_index(code)
        self.order_book_id = to_order_book_id(code, is_index=self.is_index)
        super().__init__(code, k_type, begin_date, end_date, autype)

    @classmethod
    def do_init(cls) -> None:
        return None

    @classmethod
    def do_close(cls) -> None:
        return None

    def SetBasciInfo(self) -> None:
        self.name = self.order_book_id
        self.is_stock = not self.is_index

    def _price_files(self) -> list[Path]:
        files = source_files(
            self.order_book_id,
            self.k_type,
            self.begin_date,
            self.end_date,
            is_index=self.is_index,
        )
        if self.is_index or self.k_type == KL_TYPE.K_DAY:
            return files
        root = lake_root()
        _, begin_day = _parse_bound(self.begin_date, default="1990-01-01", intraday=True, is_end=False)
        _, end_day = _parse_bound(self.end_date, default=date.today().isoformat(), intraday=True, is_end=True)
        factor_files = set(_year_files(root / "daily_bars", begin_day.year - 1, end_day.year))
        return [path for path in files if path not in factor_files]

    def _factor_files(self) -> list[Path]:
        if self.is_index or self.k_type == KL_TYPE.K_DAY:
            return []
        root = lake_root()
        _, begin_day = _parse_bound(self.begin_date, default="1990-01-01", intraday=True, is_end=False)
        _, end_day = _parse_bound(self.end_date, default=date.today().isoformat(), intraday=True, is_end=True)
        return _year_files(root / "daily_bars", begin_day.year - 1, end_day.year)

    def _query(self) -> list[tuple]:
        intraday = kltype_lt_day(self.k_type)
        if self.k_type != KL_TYPE.K_DAY and self.k_type not in _MINUTE_FREQ:
            raise CChanException(
                f"DuckDBParquet 暂不支持级别 {self.k_type}",
                ErrCode.PARA_ERROR,
            )
        if not self.is_index and self.autype not in (AUTYPE.QFQ, AUTYPE.NONE, AUTYPE.HFQ):
            raise CChanException(
                "DuckDBParquet 个股只支持 AUTYPE.QFQ / AUTYPE.HFQ / AUTYPE.NONE",
                ErrCode.PARA_ERROR,
            )
        price_files = self._price_files()
        if not price_files:
            return []
        begin, _ = _parse_bound(
            self.begin_date, default="1990-01-01", intraday=intraday, is_end=False,
        )
        end, _ = _parse_bound(
            self.end_date, default=date.today().isoformat(), intraday=intraday, is_end=True,
        )
        price_sql = _quote_paths(price_files)
        con = duckdb.connect()
        try:
            if not intraday:
                factor_sql = "cum_factor" if not self.is_index else "NULL::DOUBLE AS cum_factor"
                sql = f"""
                    SELECT trade_date, open, high, low, close, volume, turnover, {factor_sql}
                    FROM read_parquet({price_sql}, hive_partitioning=false, union_by_name=true)
                    WHERE symbol = ?
                      AND trade_date >= ?::DATE
                      AND trade_date <= ?::DATE
                    ORDER BY trade_date
                """
                return con.execute(sql, [self.order_book_id, begin, end]).fetchall()
            if self.is_index:
                sql = f"""
                    SELECT datetime, open, high, low, close, volume, turnover, NULL::DOUBLE AS cum_factor
                    FROM read_parquet({price_sql}, hive_partitioning=false, union_by_name=true)
                    WHERE symbol = ?
                      AND datetime >= ?::TIMESTAMP
                      AND datetime <= ?::TIMESTAMP
                    ORDER BY datetime
                """
                return con.execute(sql, [self.order_book_id, begin, end]).fetchall()
            factor_files = self._factor_files()
            factor_join = ""
            if factor_files:
                factor_sql = _quote_paths(factor_files)
                factor_join = f"""
                    ASOF LEFT JOIN (
                        SELECT trade_date, cum_factor
                        FROM read_parquet({factor_sql}, hive_partitioning=false, union_by_name=true)
                        WHERE symbol = ?
                    ) f ON m.d >= f.trade_date
                """
            select_factor = "f.cum_factor" if factor_files else "NULL::DOUBLE"
            params: list[object] = [self.order_book_id]
            if factor_files:
                params.append(self.order_book_id)
            params.extend([begin, end])
            sql = f"""
                WITH mins AS (
                    SELECT datetime, open, high, low, close, volume, turnover,
                           CAST(datetime AS DATE) AS d
                    FROM read_parquet({price_sql}, hive_partitioning=false, union_by_name=true)
                    WHERE symbol = ?
                )
                SELECT m.datetime, m.open, m.high, m.low, m.close, m.volume, m.turnover,
                       {select_factor}
                FROM mins m
                {factor_join}
                WHERE m.datetime >= ?::TIMESTAMP
                  AND m.datetime <= ?::TIMESTAMP
                ORDER BY m.datetime
            """
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def _scale(self, factors: list[Optional[float]]):
        if self.is_index or self.autype == AUTYPE.NONE:
            return lambda _factor: 1.0
        last = next((factor for factor in reversed(factors) if factor not in (None, 0)), None)
        if self.autype == AUTYPE.HFQ:
            return lambda factor: factor if factor else 1.0
        if last is None:
            return lambda _factor: 1.0
        return lambda factor: (factor if factor else last) / last

    def get_kl_data(self) -> Iterator[CKLine_Unit]:
        rows = self._query()
        intraday = kltype_lt_day(self.k_type)
        usable = [
            row for row in rows
            if row[1] is not None and row[2] is not None and row[3] is not None and row[4] is not None
        ]
        if not usable:
            kind = "index" if self.is_index else "stock"
            raise CChanException(
                f"DuckDBParquet 无数据({kind}): {self.order_book_id} {self.k_type} "
                f"{self.begin_date}~{self.end_date}",
                ErrCode.SRC_DATA_NOT_FOUND,
            )
        factors = [None if row[7] is None else float(row[7]) for row in usable]
        scale_of = self._scale(factors)
        for row, factor in zip(usable, factors):
            scale = scale_of(factor)
            when = row[0]
            if isinstance(when, datetime):
                ctime = CTime(
                    when.year, when.month, when.day, when.hour, when.minute, when.second,
                    auto=False,
                )
            else:
                ctime = CTime(when.year, when.month, when.day, 0, 0, auto=True)
            item = {
                DATA_FIELD.FIELD_TIME: ctime,
                DATA_FIELD.FIELD_OPEN: str2float(row[1]) * scale,
                DATA_FIELD.FIELD_HIGH: str2float(row[2]) * scale,
                DATA_FIELD.FIELD_LOW: str2float(row[3]) * scale,
                DATA_FIELD.FIELD_CLOSE: str2float(row[4]) * scale,
            }
            if row[5] is not None:
                item[DATA_FIELD.FIELD_VOLUME] = str2float(row[5])
            if row[6] is not None:
                item[DATA_FIELD.FIELD_TURNOVER] = str2float(row[6])
            yield CKLine_Unit(item)
